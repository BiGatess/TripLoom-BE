from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from smtplib import SMTPConnectError, SMTPServerDisconnected
from threading import Barrier
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from django.core import mail
from django.db import connection, transaction
from django.test import Client, TransactionTestCase, override_settings
from django.utils import timezone

from accounts.models import User
from catalog.models import ServiceReservation
from staff.models import AuditEntry
from .models import Booking, BookingEvent, Payment, PaymentReceipt, SePayTransfer
from .receipts import claim, process_one
from .sepay import receive
from .services import cancel, create, expire_batch
from .tests import service_fixture, request_for


EVENTS = "/api/v1/admin/payment-events"
PAYMENTS = "/api/v1/admin/payments"


def race(*operations):
    barrier = Barrier(len(operations))

    def run(fn):
        try:
            barrier.wait(8)
            return fn()
        finally:
            connection.close()

    with ThreadPoolExecutor(len(operations)) as pool:
        futures = [pool.submit(run, op) for op in operations]
        return [f.result(timeout=15) for f in futures]


@override_settings(SEPAY_GATEWAY="MB", SEPAY_ACCOUNT_NUMBER="0001234", SEPAY_ACCOUNT_NAME="TEST ACCOUNT",
                   SEPAY_QR_ACCOUNT="", SEPAY_SUB_ACCOUNT="", SEPAY_WEBHOOK_SECRET="fixture",
                   EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
class SettlementTests(TransactionTestCase):
    def setUp(self):
        self.owner = User.objects.create_user("payer@example.test")
        self.admin = User.objects.create_superuser("admin@example.test", None, full_name="Quản trị")
        self.svc = service_fixture(price=100000)
        req = request_for(self.svc)
        result, _ = create(self.owner, req, req["idempotencyKey"])
        self.key = result["booking"]["id"]
        self.status_url = "/api/v1/payments/booking/" + self.key + "/status"
        self.code = result["payment"]["paymentCode"]
        self.client.force_login(self.admin)

    def incoming(self, key=1, amount=100000, **fields):
        receive({"id": key, "gateway": "MB", "accountNumber": "0001234", "transactionDate": timezone.now(),
                 "transferType": "in", "transferAmount": amount, "code": self.code, "content": self.code, **fields})

    def decide(self, choice, key=1, client=None):
        return (client or self.client).post(f"{EVENTS}/{key}/reconcile",
             {"decision": choice, "reason": "Đã kiểm tra sao kê"}, content_type="application/json")

    def review_exact(self):
        # A signed transfer with a bank clock slightly ahead requires an admin even after that time passes.
        now = timezone.now()
        self.incoming(transactionDate=now + timedelta(seconds=1))
        SePayTransfer.objects.filter(pk=1).update(bank_time=now)

    def test_two_payments_preserve_total_and_external_resolution(self):
        self.incoming(1, 20000)
        self.incoming(2)
        self.incoming(2)
        p = Payment.objects.get()
        self.assertEqual((p.status, p.received, p.confirmed_at), ("NEEDS_REVIEW", 120000, None))
        self.assertEqual(self.decide("CONFIRM_PAID", 2).status_code, 409)
        self.assertFalse(self.client.get(EVENTS+"/2").json()["canConfirmPaid"])
        for _ in range(2):
            self.assertEqual(self.decide("MARK_RESOLVED_EXTERNAL", 2).status_code, 200)
        self.assertEqual(self.decide("IGNORE_EVENT", 2).status_code, 409)
        self.assertEqual(AuditEntry.objects.filter(action="MARK_RESOLVED_EXTERNAL").count(), 1)
        self.assertEqual(list(SePayTransfer.objects.order_by("pk").values_list("amount", flat=True)), [20000, 100000])
        p.refresh_from_db()
        self.assertEqual((p.received, p.booking.reservation.status), (120000, "PENDING_PAYMENT"))
        self.assertFalse(PaymentReceipt.objects.exists())

    def test_concurrent_distinct_transfers_and_replays(self):
        race(lambda: self.incoming(1, 50000), lambda: self.incoming(2, 50000), lambda: self.incoming(1, 50000))
        self.assertEqual(SePayTransfer.objects.count(), 2)
        p = Payment.objects.get()
        self.assertEqual((p.received, p.status), (100000, "NEEDS_REVIEW"))
        self.assertEqual(self.decide("CONFIRM_PAID").status_code, 409)
        self.assertFalse(PaymentReceipt.objects.exists())

    def test_after_paid_and_one_email_for_original_confirmation(self):
        self.incoming()
        confirmed = Payment.objects.get().confirmed_at
        self.incoming(2, 20000)
        p = Payment.objects.get()
        self.assertEqual((p.status, p.received, p.confirmed_at), ("PAID", 120000, confirmed))
        self.assertEqual(SePayTransfer.objects.get(pk=2).outcome, "NEEDS_REVIEW")
        self.assertEqual(self.decide("CONFIRM_PAID", 2).status_code, 409)
        self.assertEqual(self.decide("MARK_RESOLVED_EXTERNAL", 2).status_code, 200)
        self.assertTrue(process_one())
        self.assertFalse(process_one())
        self.assertEqual(PaymentReceipt.objects.get().status, "SENT")
        self.assertEqual(len(mail.outbox), 1)
        msg = mail.outbox[0]
        self.assertEqual(msg.to, [self.owner.email])
        for part in (msg.body, msg.alternatives[0].content):
            for field in [self.code, self.key, "100.000", timezone.localtime(confirmed).strftime("%H:%M"), "Đơn dịch vụ"]:
                self.assertIn(field, part)
            self.assertNotIn("120.000", part)

    def test_manual_settlement_idempotent_with_audit(self):
        self.review_exact()
        self.assertTrue(self.client.get(EVENTS+"/1").json()["canConfirmPaid"])
        for _ in range(2):
            self.assertEqual(self.decide("CONFIRM_PAID").status_code, 200)
        p = Payment.objects.get()
        self.assertEqual((p.received, p.status, p.booking.reservation.status), (100000, "PAID", "CONFIRMED"))
        self.assertIsNotNone(p.confirmed_at)
        self.assertEqual((PaymentReceipt.objects.count(), AuditEntry.objects.filter(action="CONFIRM_PAID").count()), (1, 1))

    def test_admin_and_webhook_race(self):
        self.review_exact()
        status, _ = race(lambda: self.decide("CONFIRM_PAID").status_code, lambda: self.incoming(2, 20000))
        p = Payment.objects.get()
        self.assertEqual(p.received, 120000)
        self.assertIn((status, p.status, PaymentReceipt.objects.count()), [(200, "PAID", 1), (409, "NEEDS_REVIEW", 0)])
        self.assertEqual(SePayTransfer.objects.get(pk=2).outcome, "NEEDS_REVIEW")

    def test_admin_and_expiry_race(self):
        self.review_exact()
        ServiceReservation.objects.update(expires_at=timezone.now()-timedelta(seconds=1))
        status, _ = race(lambda: self.decide("CONFIRM_PAID").status_code, expire_batch)
        self.assertEqual(status, 409)
        self.assertEqual(ServiceReservation.objects.get().status, "EXPIRED")
        self.assertEqual(BookingEvent.objects.filter(kind="EXPIRED").count(), 1)
        self.assertEqual(Payment.objects.get().status, "NEEDS_REVIEW")
        self.assertFalse(PaymentReceipt.objects.exists())

    def test_cancellation_and_webhook_race(self):
        from accounts.errors import Problem

        def cancel_order():
            try:
                cancel(self.owner, self.key, "Thay đổi ngày")
                return True
            except Problem as exc:
                self.assertEqual(exc.status_code, 409)
                return False

        cancelled, _ = race(cancel_order, self.incoming)
        p = Payment.objects.get()
        self.assertEqual(p.received, 100000)
        self.assertEqual((p.booking.reservation.status, p.status, PaymentReceipt.objects.count()),
                         ("CANCELLED", "NEEDS_REVIEW", 0) if cancelled else ("CONFIRMED", "PAID", 1))

    def test_late_delivery_after_timely_bank_transfer(self):
        now = timezone.now()
        Booking.objects.update(created_at=now-timedelta(minutes=16))
        ServiceReservation.objects.update(expires_at=now-timedelta(minutes=1))
        self.incoming(transactionDate=now-timedelta(minutes=2))
        self.assertEqual(ServiceReservation.objects.get().status, "EXPIRED")
        self.assertEqual(self.decide("CONFIRM_PAID").status_code, 409)
        self.assertFalse(PaymentReceipt.objects.exists())

    def test_unknown_permissions_filters_owner_and_decisions(self):
        self.incoming(code="", content="UNKNOWN")
        self.assertEqual(self.decide("CONFIRM_PAID").status_code, 409)
        self.assertIsNone(self.client.get(EVENTS+"/1").json()["booking"])
        self.assertEqual(self.client.get(EVENTS, {"query": "unknown", "status": "NEEDS_REVIEW", "page_size": 1}).json()["total"], 1)
        self.assertEqual(self.client.get(PAYMENTS, {"query": self.key, "status": "PENDING"}).json()["total"], 1)
        self.assertEqual(self.client.get(PAYMENTS, {"status": "PAID"}).json()["total"], 0)
        viewer = User.objects.create_user("viewer@example.test", role="STAFF", permissions=["STAFF_PAYMENT_VIEW"])
        for user, expected in [(None, 401), (self.owner, 403), (viewer, 200)]:
            client = Client()
            if user:
                client.force_login(user)
            for url in [PAYMENTS, EVENTS, EVENTS+"/1"]:
                self.assertEqual(client.get(url).status_code, expected)
            self.assertEqual(self.decide("IGNORE_EVENT", client=client).status_code, 403 if user else 401)
        self.assertEqual(client.get(self.status_url).status_code, 404)
        self.assertEqual(self.decide("IGNORE_EVENT").status_code, 200)
        self.assertFalse(PaymentReceipt.objects.exists())

    def test_qr_snapshot_receiver_and_free_order(self):
        self.client.force_login(self.owner)
        receipt = lambda: self.client.get(self.status_url).json()["payment"]
        info = receipt()["transferInstructions"]
        self.assertEqual(parse_qs(urlsplit(info["qrUrl"]).query), {"acc": ["0001234"], "bank": ["MB"], "amount": ["100000"], "des": [self.code]})
        with self.settings(SEPAY_ACCOUNT_NAME=""):
            self.assertIsNone(receipt()["transferInstructions"])
        with self.settings(SEPAY_SUB_ACCOUNT="TKP123", SEPAY_QR_ACCOUNT="0001234"):
            self.assertEqual(receipt()["transferInstructions"]["content"], "TKP123 " + self.code)
        with self.settings(SEPAY_SUB_ACCOUNT="VA001", SEPAY_QR_ACCOUNT="VA001"):
            self.assertEqual(receipt()["transferInstructions"]["accountNumber"], "VA001")
        self.incoming()
        self.assertIsNone(receipt()["transferInstructions"])
        free = request_for(service_fixture(price=0))
        free["idempotencyKey"] = "free-1"
        b, _ = create(self.owner, free, "free-1")
        fp = b["payment"]
        self.assertEqual((fp["status"], fp["transferInstructions"]), ("NOT_REQUIRED", None))
        self.incoming(2, 20000, code=fp["paymentCode"], content=fp["paymentCode"])
        p = Payment.objects.get(pk=fp["id"])
        self.assertEqual((p.status, p.received), ("NOT_REQUIRED", 20000))
        self.assertFalse(PaymentReceipt.objects.filter(payment=p).exists())

    def test_rollback_and_two_workers(self):
        with transaction.atomic():
            self.incoming()
            transaction.set_rollback(True)
        self.assertFalse(PaymentReceipt.objects.exists())
        self.assertFalse(SePayTransfer.objects.exists())
        self.incoming()
        self.assertCountEqual(race(process_one, process_one), [True, False])
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(PaymentReceipt.objects.get().attempts, 1)

    def test_ambiguous_smtp_and_abandoned_claim(self):
        self.incoming()
        with patch("bookings.receipts.get_connection") as factory:
            factory.return_value.send_messages.side_effect = SMTPServerDisconnected()
            process_one()
        self.assertEqual(PaymentReceipt.objects.get().status, "UNCERTAIN")
        self.assertFalse(process_one())
        PaymentReceipt.objects.update(status="SENDING", claimed_at=timezone.now()-timedelta(minutes=11))
        self.assertIsNone(claim())
        self.assertEqual(PaymentReceipt.objects.get().status, "UNCERTAIN")
        self.assertEqual(Payment.objects.get().status, "PAID")

    def test_explicit_failure_retries_bounded(self):
        self.incoming()
        with patch("bookings.receipts.get_connection") as factory:
            factory.return_value.open.side_effect = SMTPConnectError(421, "unavailable")
            for attempt in range(1, 5):
                self.assertTrue(process_one())
                row = PaymentReceipt.objects.get()
                self.assertEqual(row.status, "FAILED" if attempt == 4 else "QUEUED")
                self.assertEqual(row.attempts, attempt)
                self.assertGreater(row.next_attempt, timezone.now())
                self.assertFalse(process_one())
                PaymentReceipt.objects.update(next_attempt=timezone.now())
        self.assertEqual(Payment.objects.get().status, "PAID")
