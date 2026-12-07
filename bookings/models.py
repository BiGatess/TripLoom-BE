from secrets import token_hex
from uuid import uuid4

from django.conf import settings
from django.db import models
from django.db.models import F, Q
from django.utils import timezone

from catalog.models import MAX_VND, ServiceReservation


def booking_id():
    return "BK" + uuid4().hex


def payment_code():
    return "TL" + token_hex(10).upper()  # 20 alphanumeric characters fit SePay payment-code rules.


class Booking(models.Model):
    id = models.CharField(primary_key=True, max_length=34, default=booking_id)
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    reservation = models.OneToOneField(ServiceReservation, on_delete=models.PROTECT)
    request_key = models.CharField(max_length=160)
    request_hash = models.CharField(max_length=64)
    customer_name = models.CharField(max_length=150)
    customer_email = models.EmailField()
    customer_phone = models.CharField(max_length=32)
    service_name = models.CharField(max_length=150)
    destination_key = models.CharField(max_length=40)
    destination_name = models.CharField(max_length=150)
    unit_price = models.PositiveBigIntegerField()
    total = models.PositiveBigIntegerField()
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(default=timezone.now)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["owner", "request_key"], name="booking_owner_request"),
            models.CheckConstraint(condition=Q(total__lte=MAX_VND, unit_price__lte=F("total")), name="booking_safe_total"),
        ]
        indexes = [models.Index(fields=["owner", "-created_at", "id"])]


class Payment(models.Model):
    booking = models.OneToOneField(Booking, on_delete=models.PROTECT)
    code = models.CharField(max_length=34, unique=True, default=payment_code)
    status = models.CharField(max_length=16)
    received = models.PositiveBigIntegerField(default=0)
    confirmed_at = models.DateTimeField(null=True)
    updated_at = models.DateTimeField(default=timezone.now)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=Q(status__in=["PENDING", "PAID", "FAILED", "NEEDS_REVIEW", "NOT_REQUIRED"]),
                                   name="payment_valid_status"),
        ]


class BookingEvent(models.Model):
    booking = models.ForeignKey(Booking, on_delete=models.PROTECT, related_name="events")
    created_at = models.DateTimeField(default=timezone.now)
    actor = models.CharField(max_length=150)
    kind = models.CharField(max_length=20)
    title = models.CharField(max_length=150)
    detail = models.CharField(max_length=1000, blank=True)
    internal = models.BooleanField(default=False)

    class Meta:
        ordering = ["created_at", "pk"]


class SePayTransfer(models.Model):
    transaction_id = models.PositiveBigIntegerField(primary_key=True)
    payment = models.ForeignKey(Payment, null=True, on_delete=models.PROTECT)
    amount = models.PositiveBigIntegerField()
    bank_reference = models.CharField(max_length=255, blank=True)
    bank_time = models.DateTimeField()
    received_at = models.DateTimeField(auto_now_add=True)
    supplied_code = models.CharField(max_length=100, blank=True)
    receiving_account = models.CharField(max_length=100, blank=True)
    outcome = models.CharField(max_length=16, choices=[(x, x) for x in ("MATCHED", "NEEDS_REVIEW", "IGNORED", "RESOLVED")])
    decision = models.CharField(max_length=32, blank=True)
    resolution_note = models.CharField(max_length=500, blank=True)
    resolved_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.PROTECT)
    resolved_at = models.DateTimeField(null=True)
    reason = models.CharField(max_length=40)
    # Only signed bank fields needed to investigate an unmatched transfer.
    transfer_content = models.TextField(blank=True)

    class Meta:
        indexes = [models.Index(fields=["outcome", "-received_at"])]


class PaymentReceipt(models.Model):
    """One durable confirmation email per settled payment."""
    payment = models.OneToOneField(Payment, on_delete=models.PROTECT, related_name="receipt")
    status = models.CharField(max_length=10, default="QUEUED")
    attempts = models.PositiveSmallIntegerField(default=0)
    next_attempt = models.DateTimeField(default=timezone.now)
    claimed_at = models.DateTimeField(null=True)
    sent_at = models.DateTimeField(null=True)
    error_kind = models.CharField(max_length=80, blank=True)

    class Meta:
        indexes = [models.Index(fields=["status", "next_attempt"])]
        constraints = [models.CheckConstraint(condition=Q(status__in=["QUEUED", "SENDING", "SENT", "FAILED", "UNCERTAIN"]),
                                              name="receipt_valid_status")]
