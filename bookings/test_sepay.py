import hashlib
import hmac
import json
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier

from django.db import connection
from django.test import Client, TransactionTestCase, override_settings
from django.utils import timezone

from accounts.models import User
from catalog.models import ServiceReservation
from .models import BookingEvent, Payment, PaymentReceipt, SePayTransfer
from .services import create
from .tests import request_for, service_fixture


URL = "/api/v1/payments/sepay/webhook"
TEST_KEY = "test-fixture-signing-key"


@override_settings(SEPAY_WEBHOOK_SECRET=TEST_KEY, SEPAY_GATEWAY="TestBank",
                   SEPAY_ACCOUNT_NUMBER="00001", SEPAY_SUB_ACCOUNT="VA01")
class SePayTests(TransactionTestCase):
    def setUp(self):
        self.client = Client(enforce_csrf_checks=True)
        user = User.objects.create_user("payer@example.test")
        svc = service_fixture()
        req = request_for(svc)
        result, _ = create(user, req, req["idempotencyKey"])
        self.code = result["payment"]["paymentCode"]
        self.data = {"id": 123, "gateway": "TestBank", "accountNumber": "00001", "subAccount": "VA01",
                     "transactionDate": timezone.localtime().strftime("%Y-%m-%d %H:%M:%S"),
                     "code": self.code, "content": "TripLoom " + self.code, "transferType": "in",
                     "transferAmount": svc.price_per_guest_vnd, "referenceCode": "BANKREF"}

    def send(self, *, data=None, stamp=None, key=TEST_KEY, raw=None, client=None):
        body = json.dumps(self.data if data is None else data).encode()
        stamp = str(int(time.time()) if stamp is None else stamp)
        signature = hmac.new(key.encode(), stamp.encode()+b"."+body, hashlib.sha256).hexdigest()
        return (client or self.client).post(URL, body if raw is None else raw, content_type="application/json",
                HTTP_X_SEPAY_TIMESTAMP=stamp, HTTP_X_SEPAY_SIGNATURE="sha256="+signature)

    @override_settings(SEPAY_WEBHOOK_HOST="tunnel.example.test",
                       ALLOWED_HOSTS=["localhost", "tunnel.example.test", "testserver"])
    def test_public_host_is_limited_to_callback(self):
        for headers in [{"HTTP_HOST": "tunnel.example.test"},
                        {"HTTP_HOST": "localhost", "HTTP_X_FORWARDED_HOST": "tunnel.example.test"}]:
            self.assertEqual(self.client.get("/api/v1/auth/session", **headers).status_code, 404)
            self.assertEqual(self.client.get(URL, **headers).status_code, 405)
        self.assertEqual(self.client.get("/api/v1/auth/session", HTTP_HOST="localhost").status_code, 200)

    def test_auth_format_and_missing_configuration(self):
        self.assertEqual(self.client.get(URL).status_code, 405)
        self.assertEqual(self.client.post(URL, {}).status_code, 401)
        for r in [self.send(key="wrong"), self.send(raw=b"{}"), self.send(stamp=int(time.time())-301)]:
            self.assertEqual(r.status_code, 401)
        self.assertEqual(self.send(data={"id": 1}).status_code, 400)
        for config in [{"SEPAY_WEBHOOK_SECRET": ""}, {"SEPAY_ACCOUNT_NUMBER": ""}]:
            with self.settings(**config):
                self.assertEqual(self.send().status_code, 503)
        self.assertFalse(SePayTransfer.objects.exists())
        self.assertFalse(PaymentReceipt.objects.exists())

    def test_dashboard_sample_never_settles_a_booking(self):
        sample = {**self.data, "id": 0}
        self.assertEqual(self.send(data=sample, key="wrong").status_code, 401)
        self.assertEqual(self.send(data=sample, stamp=int(time.time())-301).status_code, 401)
        for _ in range(2):
            result = self.send(data=sample)
            self.assertEqual((result.status_code, result.json()), (201, {"success": True}))
        self.assertFalse(SePayTransfer.objects.exists())
        self.assertFalse(PaymentReceipt.objects.exists())
        p = Payment.objects.get()
        self.assertEqual((p.status, p.received, p.booking.reservation.status), ("PENDING", 0, "PENDING_PAYMENT"))

    def test_duplicate_delivery_concurrently(self):
        barrier = Barrier(2)
        def deliver():
            try:
                barrier.wait(5)
                response = self.send(client=Client(enforce_csrf_checks=True))
                return response.status_code, response.json()
            finally:
                connection.close()
        with ThreadPoolExecutor(2) as pool:
            results = [pool.submit(deliver) for _ in range(2)]
            for future in results:
                self.assertEqual(future.result(timeout=10), (201, {"success": True}))
        payment = Payment.objects.get()
        self.assertEqual((payment.status, payment.received), ("PAID", self.data["transferAmount"]))
        self.assertEqual(payment.booking.reservation.status, "CONFIRMED")
        self.assertEqual(SePayTransfer.objects.get().outcome, "MATCHED")
        self.assertEqual(BookingEvent.objects.filter(kind="CONFIRMED").count(), 1)
        self.send(data={**self.data, "id": 456})
        self.assertEqual(SePayTransfer.objects.get(pk=456).outcome, "NEEDS_REVIEW")
        self.assertEqual(Payment.objects.get().status, "PAID")

    def test_other_receiver_direction_and_unmatched_codes(self):
        for i, diff in enumerate([{"gateway": "OtherBank"}, {"accountNumber": "1"}, {"subAccount": ""},
                                  {"transferType": "out"}, {"code": None, "content": "no code"},
                                  {"code": None, "content": self.code + " TL" + "A"*32}], start=1):
            self.assertEqual(self.send(data={**self.data, "id": i, **diff}).status_code, 201)
            self.assertEqual(SePayTransfer.objects.get(pk=i).outcome, "IGNORED" if i <= 4 else "NEEDS_REVIEW")
        self.assertEqual(Payment.objects.get().status, "PENDING")
        self.send(data={**self.data, "code": None})
        self.assertEqual(Payment.objects.get().status, "PAID")

    def test_legacy_code_truncated_by_gateway(self):
        self.assertEqual(len(self.code), 22)
        legacy = "TL" + "F"*32
        Payment.objects.update(code=legacy)
        self.send(data={**self.data, "code": legacy[:22], "content": "TripLoom " + legacy})
        self.assertEqual(Payment.objects.get().status, "PAID")

    def test_wrong_amount_and_late_funds(self):
        self.send(data={**self.data, "transferAmount": 100})
        p = Payment.objects.get()
        self.assertEqual((p.status, p.received), ("NEEDS_REVIEW", 100))
        ServiceReservation.objects.update(expires_at=timezone.now()-timedelta(seconds=2))
        self.send(data={**self.data, "id": 2})
        p.refresh_from_db()
        self.assertEqual(p.booking.reservation.status, "EXPIRED")
        self.assertEqual((p.status, p.received), ("NEEDS_REVIEW", self.data["transferAmount"]+100))
        self.assertEqual(SePayTransfer.objects.filter(outcome="NEEDS_REVIEW").count(), 2)
