import hashlib
import json
from datetime import timedelta

from django.db import transaction
from django.db.models import Case, CharField, F, Prefetch, Q, Value, When
from django.db.models.functions import Now
from django.shortcuts import get_object_or_404
from django.utils import timezone

from accounts.access import can_manage_module
from accounts.errors import Problem
from accounts.models import User
from catalog.models import MAX_VND, ServiceReservation, TravelService
from catalog.queries import availability
from staff.audit import record_event
from staff.queries import page

from .models import Booking, BookingEvent, Payment, PaymentReceipt
from .serializers import booking_data, payment_data


def event(b, actor, kind, title, detail="", *, internal=False):
    BookingEvent.objects.create(booking=b, kind=kind, actor=actor.full_name if actor else "TripLoom",
                                title=title, detail=detail, internal=internal)


def bundle(b, *, staff=False, show_payment=True):
    return {"booking": booking_data(b, staff=staff), "payment": payment_data(b) if show_payment else None}


def transition(b, state, payment_status, now):
    hold, p = b.reservation, b.payment
    hold.status = state
    hold.save(update_fields=["status"])
    p.status, p.updated_at = payment_status, now
    p.save(update_fields=["status", "updated_at"])
    b.updated_at = now
    b.save(update_fields=["updated_at"])


def expire_locked(b, now):
    # Every writer of payment/hold state acquires the booking row first.
    hold = b.reservation
    if hold.status != "PENDING_PAYMENT" or hold.expires_at > now:
        return False
    status = "FAILED" if b.payment.status == "PENDING" else b.payment.status
    transition(b, "EXPIRED", status, now)
    event(b, None, "EXPIRED", "Hết thời gian giữ chỗ")
    return True


def locked(key, owner=None):
    rows = Booking.objects.select_for_update()
    if owner is not None:
        rows = rows.filter(owner=owner)
    b = get_object_or_404(rows, pk=key)
    expire_locked(b, timezone.now())
    return b


@transaction.atomic
def create(owner, data, header):
    key = data["idempotencyKey"]
    if key != header:
        raise Problem(400, "VALIDATION_ERROR", "Khóa trong header và nội dung phải trùng nhau.")
    payload = {k: v for k, v in data.items() if k != "idempotencyKey"}
    digest = hashlib.sha256(json.dumps(payload, default=str, sort_keys=True).encode()).hexdigest()
    # A stable owner row exists even before the first request with this key.
    User.objects.select_for_update(no_key=True).only("id").get(pk=owner.pk)
    existing = Booking.objects.filter(owner=owner, request_key=key).values_list("pk", flat=True).first()
    if existing:
        b = locked(existing, owner)
        if b.request_hash != digest:
            raise Problem(409, "CONFLICT", "Khóa đặt đơn đã được dùng cho nội dung khác.")
        return bundle(b), False

    day, count = data["serviceDate"], data["guestCount"]
    if day < timezone.localdate():
        raise Problem(400, "VALIDATION_ERROR", "Ngày sử dụng đã qua.", {"serviceDate": "Chọn hôm nay hoặc ngày sau."})
    # All creators and capacity editors lock the service, including on previously empty dates.
    svc = get_object_or_404(TravelService.objects.select_for_update(), pk=data["serviceId"])
    slots = availability(svc.pk, day)
    price = svc.price_per_guest_vnd
    if price is None:
        raise Problem(409, "CONFLICT", "Dịch vụ chưa có giá chính thức.")
    if price != data["acknowledgedUnitPriceVnd"]:
        raise Problem(409, "PRICE_CHANGED", "Đơn giá đã thay đổi. Vui lòng xác nhận lại.",
                      meta={"latestUnitPriceVnd": price})
    if count > slots["remainingCapacity"]:
        raise Problem(409, "INSUFFICIENT_CAPACITY", "Số chỗ còn lại không đủ.",
                      meta={"remainingCapacity": slots["remainingCapacity"]})
    if price * count > MAX_VND:
        raise Problem(400, "VALIDATION_ERROR", "Tổng tiền vượt giới hạn được hỗ trợ.")
    now = timezone.now()
    free = price == 0
    hold = ServiceReservation.objects.create(service=svc, service_date=day, guest_count=count,
            status="CONFIRMED" if free else "PENDING_PAYMENT", expires_at=None if free else now + timedelta(minutes=15))
    b = Booking.objects.create(owner=owner, reservation=hold, request_key=key, request_hash=digest,
            customer_name=data["contactName"], customer_email=owner.email, customer_phone=data["contactPhone"],
            service_name=svc.name, destination_key=svc.destination_id, destination_name=svc.destination.name,
            unit_price=price, total=price*count, created_at=now, updated_at=now)
    Payment.objects.create(booking=b, status="NOT_REQUIRED" if free else "PENDING", updated_at=now)
    event(b, owner, "CREATED", "Đã xác nhận · Miễn phí" if free else "Đã tạo đơn giữ chỗ 15 phút")
    return bundle(b), True


@transaction.atomic
def detail(actor, key, *, staff=False):
    b = locked(key, None if staff else actor)
    return bundle(b, staff=staff, show_payment=not staff or can_manage_module(actor, "STAFF_PAYMENT_VIEW"))


def listing(actor, params, *, staff=False):
    events = BookingEvent.objects.all()
    rows = Booking.objects.select_related("payment", "reservation")
    if not staff:
        rows = rows.filter(owner=actor)
        events = events.filter(internal=False)
    rows = rows.prefetch_related(Prefetch("events", queryset=events)).annotate(effective_status=Case(
        When(reservation__status="PENDING_PAYMENT", reservation__expires_at__lte=Now(), then=Value("EXPIRED")),
        default=F("reservation__status"), output_field=CharField()))
    if params["status"] != "ALL":
        rows = rows.filter(effective_status=params["status"])
    if params.get("service_date"):
        rows = rows.filter(reservation__service_date=params["service_date"])
    if params.get("service_id", "ALL") != "ALL":
        rows = rows.filter(reservation__service_id=params["service_id"])
    if term := params["query"]:
        rows = rows.filter(Q(id__icontains=term) | Q(service_name__icontains=term) |
                           Q(customer_name__icontains=term) | Q(payment__code__icontains=term))
    return page(rows.order_by("-created_at", "pk"), params, lambda b: booking_data(b, staff=staff))


def cancel(actor, key, reason, *, staff=False):
    # Commit an overdue transition even when cancellation is subsequently rejected.
    with transaction.atomic():
        b = locked(key, None if staff else actor)
        if b.reservation.status == "CANCELLED":
            return booking_data(b, staff=staff)
        if b.reservation.status == "PENDING_PAYMENT" and b.payment.status == "PENDING":
            transition(b, "CANCELLED", "FAILED", timezone.now())
            event(b, None if staff else actor, "CANCELLED", "Đã hủy đơn và giải phóng chỗ", "" if staff else reason)
            record_event(actor, "BOOKING", key, b.service_name, "BOOKING_CANCEL", "Hủy đơn dịch vụ", reason)
            return booking_data(b, staff=staff)
    raise Problem(409, "CONFLICT", "Đơn không còn đủ điều kiện hủy.")


@transaction.atomic
def add_note(actor, key, content):
    b = locked(key)
    event(b, actor, "NOTE", "Ghi chú hỗ trợ", content, internal=True)
    b.updated_at = timezone.now()
    b.save(update_fields=["updated_at"])
    record_event(actor, "BOOKING", key, b.service_name, "BOOKING_NOTE", "Thêm ghi chú hỗ trợ")
    return booking_data(b, staff=True)


def lock_for_settlement(key):
    service_id = get_object_or_404(Booking.objects.select_related("reservation"), pk=key).reservation.service_id
    TravelService.objects.select_for_update().only("pk").get(pk=service_id)
    return locked(key)


def settle_locked(b, now, actor=None):
    transition(b, "CONFIRMED", "PAID", now)
    b.payment.confirmed_at = now
    b.payment.save(update_fields=["confirmed_at"])
    PaymentReceipt.objects.create(payment=b.payment)
    event(b, actor, "CONFIRMED", "Đã xác nhận thanh toán")


@transaction.atomic
def confirm_matched_payment(key, amount):
    """Compatibility entry for an already verified transfer not yet recorded."""
    b = lock_for_settlement(key)
    now = timezone.now()
    if (b.reservation.status != "PENDING_PAYMENT" or b.reservation.expires_at <= now
            or b.payment.status != "PENDING" or b.payment.received or amount != b.total or amount <= 0):
        return False
    b.payment.received = amount
    b.payment.save(update_fields=["received"])
    settle_locked(b, now)
    return True


@transaction.atomic
def expire_batch(limit=100):
    due = Booking.objects.filter(reservation__status="PENDING_PAYMENT", reservation__expires_at__lte=Now())
    batch = list(due.order_by("pk").select_for_update(of=("self",), skip_locked=True)[:limit])
    return sum(expire_locked(b, timezone.now()) for b in batch)
