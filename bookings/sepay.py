"""Authenticated transaction notifications from SePay. Session cookies are not used."""
import hashlib
import hmac
import json
import re
import time
from datetime import datetime
from zoneinfo import ZoneInfo

from django.conf import settings
from django.db import transaction
from django.http import JsonResponse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST
from rest_framework import serializers

from catalog.models import MAX_VND
from .models import Payment, SePayTransfer
from .services import event, lock_for_settlement, settle_locked


CODE = re.compile(r"(?<![A-Z0-9])TL(?:[0-9A-F]{32}|[0-9A-F]{20})(?![A-Z0-9])")
BANK_ZONE = ZoneInfo("Asia/Ho_Chi_Minh")


class Notification(serializers.Serializer):
    id = serializers.IntegerField(min_value=0, max_value=2**63-1)
    gateway = serializers.CharField(max_length=100)
    accountNumber = serializers.CharField(max_length=100)
    subAccount = serializers.CharField(max_length=100, required=False, allow_blank=True, allow_null=True)
    transferType = serializers.ChoiceField(choices=["in", "out"])
    transferAmount = serializers.IntegerField(min_value=1, max_value=MAX_VND)
    transactionDate = serializers.CharField(max_length=19)
    referenceCode = serializers.CharField(max_length=255, required=False, allow_blank=True, allow_null=True)
    content = serializers.CharField(max_length=8192, allow_blank=True)
    code = serializers.CharField(max_length=100, required=False, allow_blank=True, allow_null=True)

    def validate_transactionDate(self, value):
        try:
            return datetime.strptime(value, "%Y-%m-%d %H:%M:%S").replace(tzinfo=BANK_ZONE)
        except ValueError:
            raise serializers.ValidationError("Invalid bank timestamp.")


def authentic(request):
    stamp = request.headers.get("X-SePay-Timestamp", "")
    signature = request.headers.get("X-SePay-Signature", "")
    if not re.fullmatch(r"[0-9]{1,12}", stamp) or abs(int(time.time()) - int(stamp)) > 300:
        return False
    if not re.fullmatch(r"sha256=[a-f0-9]{64}", signature):
        return False
    digest = hmac.new(settings.SEPAY_WEBHOOK_SECRET.encode(), stamp.encode() + b"." + request.body, hashlib.sha256)
    return hmac.compare_digest(signature, "sha256=" + digest.hexdigest())


def payment_code(data):
    parsed = (data.get("code") or "").upper()
    candidates = set(CODE.findall(data["content"].upper()))
    if len(candidates) == 1:
        full = candidates.pop()
        # A legacy 32-character suffix may have been truncated by SePay's 20-character rule.
        if not parsed or parsed == full or (len(full) == 34 and parsed == full[:22]):
            return full
        return None
    if not candidates and CODE.fullmatch(parsed):
        return parsed
    return None


@transaction.atomic
def receive(data):
    code = payment_code(data)
    transfer, new = SePayTransfer.objects.get_or_create(transaction_id=data["id"], defaults={
        "bank_time": data["transactionDate"], "amount": data["transferAmount"], "supplied_code": code or data.get("code") or "",
        "receiving_account": data.get("subAccount") or data["accountNumber"],
        "bank_reference": data.get("referenceCode") or "", "transfer_content": data["content"],
        "outcome": "NEEDS_REVIEW", "reason": "UNKNOWN_CODE",
    })
    if not new:
        return
    receiver_matches = (data["gateway"].casefold() == settings.SEPAY_GATEWAY.casefold()
                        and data["accountNumber"] == settings.SEPAY_ACCOUNT_NUMBER
                        and (not settings.SEPAY_SUB_ACCOUNT or data.get("subAccount") == settings.SEPAY_SUB_ACCOUNT))
    if not receiver_matches or data["transferType"] != "in":
        transfer.outcome = "IGNORED"
        transfer.reason = "WRONG_RECEIVER" if not receiver_matches else "OUTGOING"
        transfer.save(update_fields=["outcome", "reason"])
        return
    payment = Payment.objects.select_related("booking").filter(code=code).first() if code else None
    if payment is None:
        return
    b = lock_for_settlement(payment.booking_id)
    p = b.payment
    transfer.payment = p
    p.received += transfer.amount
    now = timezone.now()
    p.updated_at = now
    p.save(update_fields=["received", "updated_at"])
    timely = b.created_at.replace(microsecond=0) <= transfer.bank_time <= now
    if (timely and b.reservation.status == "PENDING_PAYMENT" and now < b.reservation.expires_at
            and p.status == "PENDING" and transfer.amount == p.received == b.total):
        settle_locked(b, now)
        transfer.outcome, transfer.reason = "MATCHED", "EXACT_PAYMENT"
    else:
        transfer.reason = ("BANK_TIME" if not timely else "AMOUNT_MISMATCH" if transfer.amount != b.total
                           else "ORDER_OR_PAYMENT_STATE")
        if p.status not in ("NOT_REQUIRED", "PAID"):
            p.status = "NEEDS_REVIEW"
            p.save(update_fields=["status"])
            b.updated_at = now
            b.save(update_fields=["updated_at"])
            event(b, None, "NEEDS_REVIEW", "Khoản chuyển tiền cần đối soát")
    transfer.save(update_fields=["payment", "outcome", "reason"])



@csrf_exempt
@require_POST
def webhook(request):
    # HMAC covers the original request bytes, before JSON decoding.
    if not settings.SEPAY_WEBHOOK_SECRET:
        return JsonResponse({"success": False, "message": "Webhook not configured"}, status=503)
    if not authentic(request):
        return JsonResponse({"success": False}, status=401)
    if not settings.SEPAY_ACCOUNT_NUMBER or not settings.SEPAY_GATEWAY:
        return JsonResponse({"success": False, "message": "Receiver not configured"}, status=503)
    if request.content_type != "application/json":
        return JsonResponse({"success": False}, status=415)
    try:
        payload = json.loads(request.body)
    except (ValueError, UnicodeError, RecursionError):
        return JsonResponse({"success": False}, status=400)
    form = Notification(data=payload)
    if not form.is_valid():
        return JsonResponse({"success": False}, status=400)
    # The dashboard's signed connectivity sample has id=0. It is not a bank transfer.
    if form.validated_data["id"] > 0:
        receive(form.validated_data)
    return JsonResponse({"success": True}, status=201)
