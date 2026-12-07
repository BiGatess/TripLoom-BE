import re
from urllib.parse import urlencode

from django.conf import settings
from django.utils import timezone
from rest_framework import serializers

from accounts.serializers import InputSerializer
from catalog.models import MAX_VND
from staff.serializers import PageQuery, timestamp


class CreateBooking(InputSerializer):
    serviceId = serializers.CharField(max_length=40)
    serviceDate = serializers.DateField()
    guestCount = serializers.IntegerField(min_value=1, max_value=2147483647)
    contactName = serializers.CharField(min_length=2, max_length=150)
    contactPhone = serializers.RegexField(r"\A\+?[0-9][0-9 ()-]{6,29}[0-9]\Z")
    acknowledgedUnitPriceVnd = serializers.IntegerField(min_value=0, max_value=MAX_VND)
    idempotencyKey = serializers.RegexField(r"\A[A-Za-z0-9._:-]{1,160}\Z")


class BookingQuery(PageQuery):
    status = serializers.ChoiceField(choices=("ALL", "PENDING_PAYMENT", "CONFIRMED", "EXPIRED", "CANCELLED"), default="ALL")
    service_date = serializers.DateField(required=False)
    service_id = serializers.CharField(max_length=40, required=False)


class Cancellation(InputSerializer):
    reason = serializers.CharField(min_length=5, max_length=500)


class Note(InputSerializer):
    content = serializers.CharField(min_length=3, max_length=1000)


def booking_data(b, *, staff=False):
    hold, payment = b.reservation, b.payment
    status = getattr(b, "effective_status", hold.status)
    payment_status = "FAILED" if status == "EXPIRED" and payment.status == "PENDING" else payment.status
    can_cancel = status == "PENDING_PAYMENT" and payment_status == "PENDING"
    events = [e for e in b.events.all() if staff or not e.internal]
    return {
        "id": b.pk, "ownerId": str(b.owner_id), "customerName": b.customer_name,
        "customerEmail": b.customer_email, "customerPhone": b.customer_phone,
        "serviceId": hold.service_id, "serviceName": b.service_name,
        "destinationId": b.destination_key, "destinationName": b.destination_name,
        "serviceDate": hold.service_date.isoformat(), "guestCount": hold.guest_count,
        "unitPriceSnapshotVnd": b.unit_price, "totalAmountVnd": b.total,
        "status": status, "paymentId": str(payment.pk), "paymentCode": payment.code,
        "paymentStatus": payment_status, "expiresAt": timestamp(hold.expires_at),
        "createdAt": timestamp(b.created_at), "updatedAt": timestamp(b.updated_at),
        "canCustomerCancel": can_cancel, "canStaffCancel": staff and can_cancel, "internalNotice": "",
        "timeline": [{"id": str(e.pk), "timestamp": timestamp(e.created_at), "actor": e.actor,
                      "title": e.title, "detail": e.detail} for e in events],
        "supportNotes": [{"id": str(e.pk), "createdAt": timestamp(e.created_at), "author": e.actor,
                          "content": e.detail} for e in reversed(events) if staff and e.kind == "NOTE"],
    }


def transfer_instructions(b):
    r = b.reservation
    if (r.status != "PENDING_PAYMENT" or b.payment.status != "PENDING" or not r.expires_at
            or r.expires_at <= timezone.now() or not b.total):
        return None
    bank = settings.SEPAY_GATEWAY
    account = settings.SEPAY_QR_ACCOUNT or settings.SEPAY_ACCOUNT_NUMBER
    name = settings.SEPAY_ACCOUNT_NAME
    # A content-based subAccount is not necessarily a bank-routable VA.
    if (not name or not settings.SEPAY_WEBHOOK_SECRET or not settings.SEPAY_ACCOUNT_NUMBER
            or not re.fullmatch(r"[A-Za-z0-9]{2,40}", bank)
            or not re.fullmatch(r"[A-Za-z0-9]{3,50}", account)
            or (settings.SEPAY_SUB_ACCOUNT and not settings.SEPAY_QR_ACCOUNT)
            or account not in (settings.SEPAY_ACCOUNT_NUMBER, settings.SEPAY_SUB_ACCOUNT)):
        return None
    content = b.payment.code
    if settings.SEPAY_SUB_ACCOUNT and account != settings.SEPAY_SUB_ACCOUNT:
        # A content-based virtual account routes to the main bank account by its memo.
        content = f"{settings.SEPAY_SUB_ACCOUNT} {content}"
    query = urlencode({"acc": account, "bank": bank, "amount": b.total, "des": content})
    return {"bankName": bank, "accountName": name, "accountNumber": account, "amountVnd": b.total,
            "content": content, "qrUrl": "https://vietqr.app/img?" + query}


def payment_data(b, *, status=None):
    p = b.payment
    return {
        "id": str(p.pk), "paymentCode": p.code, "bookingId": b.pk, "serviceName": b.service_name,
        "customerName": b.customer_name, "expectedAmountVnd": b.total, "receivedAmountVnd": p.received,
        "status": status or p.status, "expiresAt": timestamp(b.reservation.expires_at),
        "confirmedAt": timestamp(p.confirmed_at), "transferInstructions": transfer_instructions(b),
        "updatedAt": timestamp(p.updated_at),
    }
