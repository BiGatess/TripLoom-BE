from django.db import transaction
from django.db.models import Case, CharField, F, Q, Value, When
from django.db.models.functions import Now
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import serializers
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.access import AdminOnly, StaffModuleAccess
from accounts.errors import Problem
from accounts.serializers import InputSerializer
from accounts.views import inputs
from staff.audit import record_event
from staff.queries import page
from staff.serializers import PageQuery, timestamp
from .models import Payment, SePayTransfer
from .serializers import booking_data, payment_data
from .services import lock_for_settlement, locked, settle_locked


class PaymentQuery(PageQuery):
    status = serializers.ChoiceField(choices=("ALL", "PAID", "PENDING", "FAILED", "NEEDS_REVIEW", "NOT_REQUIRED"), default="ALL")


class EventQuery(PageQuery):
    status = serializers.ChoiceField(choices=("ALL", "RECEIVED", "MATCHED", "IGNORED", "NEEDS_REVIEW", "RESOLVED"), default="ALL")


class Decision(InputSerializer):
    decision = serializers.ChoiceField(choices=("CONFIRM_PAID", "MARK_RESOLVED_EXTERNAL", "IGNORE_EVENT"))
    reason = serializers.CharField(min_length=5, max_length=500)


REASONS = {
    "BANK_TIME": "Thời gian giao dịch chưa phù hợp với thời điểm đặt đơn.",
    "AMOUNT_MISMATCH": "Số tiền chuyển khác tổng tiền của đơn.",
    "ORDER_OR_PAYMENT_STATE": "Đơn hoặc thanh toán không còn đủ điều kiện tự xác nhận.",
    "UNKNOWN_CODE": "Không xác định được đơn từ mã chuyển khoản.",
    "WRONG_RECEIVER": "Sai tài khoản hoặc ngân hàng nhận.", "OUTGOING": "Giao dịch tiền ra.",
}


def event_data(row):
    p = row.payment
    return {"id": str(row.pk), "transactionRef": row.bank_reference or str(row.pk),
            "paymentId": str(p.pk) if p else None, "paymentCode": p.code if p else row.supplied_code or None,
            "bookingId": p.booking_id if p else None, "transferContent": row.transfer_content,
            "amountReceivedVnd": row.amount, "expectedAmountVnd": p.booking.total if p else None,
            "receivingAccount": row.receiving_account, "occurredAt": timestamp(row.bank_time),
            "status": row.outcome, "mismatchReason": REASONS.get(row.reason),
            "resolutionNote": row.resolution_note, "resolvedAt": timestamp(row.resolved_at),
            "resolvedBy": row.resolved_by.full_name if row.resolved_by_id else ""}


def events():
    return SePayTransfer.objects.select_related("payment__booking", "resolved_by")


def can_confirm(row, b, now):
    return bool(b and row.outcome == "NEEDS_REVIEW" and b.payment.status == "NEEDS_REVIEW"
                and b.reservation.status == "PENDING_PAYMENT" and b.reservation.expires_at > now
                and b.created_at.replace(microsecond=0) <= row.bank_time <= now
                and row.amount == b.payment.received == b.total and b.total > 0
                and not SePayTransfer.objects.filter(payment_id=b.payment.pk).exclude(pk=row.pk).exists())


class PaymentRead(APIView):
    permission_classes = [StaffModuleAccess]
    required_staff_permission = "STAFF_PAYMENT_VIEW"


class Payments(PaymentRead):
    def get(self, request):
        query = inputs(PaymentQuery, request.query_params)
        rows = Payment.objects.select_related("booking__reservation").annotate(current_status=Case(
            When(status="PENDING", booking__reservation__expires_at__lte=Now(), then=Value("FAILED")),
            default=F("status"), output_field=CharField()))
        if query["status"] != "ALL":
            rows = rows.filter(current_status=query["status"])
        if term := query["query"]:
            rows = rows.filter(Q(code__icontains=term) | Q(booking__id__icontains=term) |
                               Q(booking__service_name__icontains=term) | Q(booking__customer_name__icontains=term))
        return Response(page(rows.order_by("-updated_at", "-pk"), query,
                             lambda p: payment_data(p.booking, status=p.current_status)))


class Transfers(PaymentRead):
    def get(self, request):
        query = inputs(EventQuery, request.query_params)
        rows = events()
        if query["status"] != "ALL":
            rows = rows.filter(outcome=query["status"])
        if term := query["query"]:
            rows = rows.filter(Q(bank_reference__icontains=term) | Q(transaction_id__icontains=term) |
                               Q(transfer_content__icontains=term) | Q(payment__booking__id__icontains=term) |
                               Q(supplied_code__icontains=term))
        return Response(page(rows.order_by("-bank_time", "-pk"), query, event_data))


class TransferDetail(PaymentRead):
    @transaction.atomic
    def get(self, request, key):
        row = get_object_or_404(events(), pk=key)
        b = locked(row.payment.booking_id) if row.payment_id else None
        if b:
            row = events().get(pk=key)
        return Response({"event": event_data(row), "payment": payment_data(b) if b else None,
                         "booking": booking_data(b) if b else None, "canReconcile": request.user.role == "ADMIN",
                         "canConfirmPaid": request.user.role == "ADMIN" and can_confirm(row, b, timezone.now())})


class Reconcile(APIView):
    permission_classes = [AdminOnly]

    @transaction.atomic
    def post(self, request, key):
        data = inputs(Decision, request.data)
        # Webhooks and admin settlement both acquire the service then booking lock.
        original = get_object_or_404(SePayTransfer.objects.select_related("payment"), pk=key)
        b = lock_for_settlement(original.payment.booking_id) if original.payment_id else None
        row = events().select_for_update(of=("self",)).get(pk=key)
        choice, reason = data["decision"], data["reason"]
        if row.outcome != "NEEDS_REVIEW":
            if (row.decision, row.resolved_by_id, row.resolution_note) == (choice, request.user.pk, reason):
                return Response(event_data(row))
            raise Problem(409, "CONFLICT", "Giao dịch đã được xử lý.")
        now = timezone.now()
        if choice == "CONFIRM_PAID":
            if not can_confirm(row, b, now):
                # Commit expiry observed while holding the booking lock.
                conflict = Problem(409, "CONFLICT", "Đơn, thời hạn hoặc tổng thực nhận không đủ điều kiện xác nhận.")
                return Response(conflict.detail, status=409)
            settle_locked(b, now, actor=request.user)
            row.outcome = "MATCHED"
        else:
            row.outcome = "RESOLVED" if choice == "MARK_RESOLVED_EXTERNAL" else "IGNORED"
        row.decision, row.resolution_note = choice, reason
        row.resolved_at, row.resolved_by = now, request.user
        row.save(update_fields=["decision", "outcome", "resolution_note", "resolved_at", "resolved_by"])
        record_event(request.user, "PAYMENT_EVENT", row.pk, row.supplied_code or str(row.pk),
                     choice, "Đối soát giao dịch", reason, {"status": "NEEDS_REVIEW"}, {"status": row.outcome})
        return Response(event_data(row))
