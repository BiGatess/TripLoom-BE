import json
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from threading import Barrier, Event
from time import sleep

from django.core.management import call_command
from django.db import OperationalError, close_old_connections, connection, transaction
from django.test import TestCase, TransactionTestCase
from django.utils import timezone
from rest_framework.test import APIClient

from accounts.errors import Problem
from accounts.models import User
from catalog.models import Category, City, Destination, ServiceReservation, TravelService
from catalog.queries import availability
from staff.models import AuditEntry
from . import services
from .models import Booking, BookingEvent, Payment


ROOT = "/api/v1/"


def service_fixture(price=120000, capacity=1):
    city, _ = City.objects.get_or_create(name="Huế")
    cat, _ = Category.objects.get_or_create(city=city, name="Di sản", slug="di-san")
    dest, _ = Destination.objects.get_or_create(category=cat, name="Điện Huế", region=city.name)
    return TravelService.objects.create(destination=dest, name="Vé tham quan", price_per_guest_vnd=price,
                                       max_daily_capacity=capacity)


def request_for(svc):
    return {"serviceId": svc.pk, "serviceDate": timezone.localdate() + timedelta(days=1),
            "contactName": "Ngọc Anh", "contactPhone": "0912345678", "guestCount": 1,
            "acknowledgedUnitPriceVnd": svc.price_per_guest_vnd, "idempotencyKey": "request-1"}


class BookingApiTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("member@example.test", full_name="Khách")
        self.svc = service_fixture()
        self.req = request_for(self.svc)
        self.req["serviceDate"] = self.req["serviceDate"].isoformat()
        self.client = APIClient()
        self.client.force_login(self.user)

    def post(self, url="bookings", data=None, key="request-1"):
        return self.client.post(ROOT + url, self.req if data is None else data, format="json", HTTP_IDEMPOTENCY_KEY=key)

    def create(self):
        r = self.post()
        self.assertEqual(r.status_code, 201, r.content)
        return r.json()["booking"]

    def test_snapshot_and_replay_after_sellout_price_change_and_cancellation(self):
        original = self.create()
        self.assertEqual(original["totalAmountVnd"], 120000)
        self.assertEqual(datetime.fromisoformat(original["expiresAt"]) - datetime.fromisoformat(original["createdAt"]), timedelta(minutes=15))
        TravelService.objects.filter(pk=self.svc.pk).update(price_per_guest_vnd=50000, name="Giá mới")
        self.assertEqual(self.post().json()["booking"], original)
        other_input = self.post(data={**self.req, "contactName": "Người khác"})
        self.assertEqual(other_input.status_code, 409)
        path = "bookings/" + original["id"] + "/cancel"
        for _ in range(2):
            self.assertEqual(self.post(path, {"reason": "Đổi ngày đi"}).json()["status"], "CANCELLED")
        replay = self.post().json()["booking"]
        self.assertEqual((replay["status"], replay["expiresAt"]), ("CANCELLED", original["expiresAt"]))
        self.assertEqual(BookingEvent.objects.filter(kind="CANCELLED").count(), 1)
        self.assertEqual(Payment.objects.count(), 1)
        self.assertEqual(self.client.get(ROOT+"bookings", {"status": "CANCELLED", "query": original["id"]}).json()["total"], 1)

    def test_free_confirmed_consumes_seat_and_explicit_zero(self):
        self.svc.price_per_guest_vnd = 0
        self.svc.save()
        self.req["acknowledgedUnitPriceVnd"] = None
        self.assertEqual(self.post().status_code, 400)
        self.req["acknowledgedUnitPriceVnd"] = 0
        b = self.create()
        self.assertEqual((b["status"], b["totalAmountVnd"], b["paymentStatus"], b["expiresAt"]),
                         ("CONFIRMED", 0, "NOT_REQUIRED", None))
        self.assertEqual(self.post().json()["booking"]["id"], b["id"])
        self.assertEqual(self.client.get(ROOT+"payments/booking/"+b["id"]+"/status").json()["payment"]["receivedAmountVnd"], 0)
        self.assertEqual(availability(self.svc.pk, timezone.localdate()+timedelta(days=1))["remainingCapacity"], 0)

    def test_same_key_is_independent_for_different_users(self):
        TravelService.objects.filter(pk=self.svc.pk).update(max_daily_capacity=2)
        first = self.create()
        other = User.objects.create_user("second@example.test")
        self.client.force_login(other)
        second = self.create()
        self.assertNotEqual(first["id"], second["id"])
        self.assertEqual(second["ownerId"], str(other.pk))
        self.assertEqual(self.post().json()["booking"]["id"], second["id"])
        self.assertEqual(self.client.get(ROOT+"bookings").json()["total"], 1)

    def test_input_visibility_capacity_and_price_errors(self):
        for diff in [{"serviceDate": "1999-01-01"}, {"guestCount": 0}, {"guestCount": 1.5}, {"contactPhone": "invalid"},
                     {"contactName": "A"}, {"ownerId": str(self.user.pk)}, {"totalAmountVnd": 0}, {"status": "PAID"}]:
            self.assertEqual(self.post(data={**self.req, **diff}).status_code, 400, diff)
        self.assertEqual(self.post(key="bad").status_code, 400)
        self.assertEqual(self.post(data={**self.req, "acknowledgedUnitPriceVnd": 0}).json()["meta"]["latestUnitPriceVnd"], 120000)
        self.assertEqual(self.post(data={**self.req, "guestCount": 2}).json()["meta"]["remainingCapacity"], 1)
        self.svc.destination.category.status = "HIDDEN"
        self.svc.destination.category.save()
        self.assertEqual(self.post().status_code, 404)
        self.assertFalse(Booking.objects.exists())
        self.assertFalse(ServiceReservation.objects.exists())

    def test_matched_payment_and_repeated_read_are_final(self):
        b = self.create()
        self.assertFalse(services.confirm_matched_payment(b["id"], 1))
        self.assertTrue(services.confirm_matched_payment(b["id"], 120000))
        self.assertFalse(services.confirm_matched_payment(b["id"], 120000))
        self.assertEqual(self.post("bookings/"+b["id"]+"/cancel", {"reason": "Xin hủy đơn"}).status_code, 409)
        for _ in range(2):
            result = self.client.get(ROOT+"payments/booking/"+b["id"]+"/status").json()
            self.assertEqual((result["booking"]["status"], result["payment"]["receivedAmountVnd"]), ("CONFIRMED", 120000))
        self.assertEqual(services.expire_batch(), 0)

    def test_review_expiry_before_and_after_worker(self):
        b = self.create()
        Payment.objects.update(status="NEEDS_REVIEW", received=1000)
        cancel = "bookings/"+b["id"]+"/cancel"
        self.assertEqual(self.post(cancel, {"reason": "Hủy đơn này"}).status_code, 409)
        ServiceReservation.objects.update(expires_at=timezone.now()-timedelta(seconds=1))
        self.assertEqual(availability(self.svc.pk, timezone.localdate()+timedelta(days=1))["remainingCapacity"], 1)
        self.assertEqual(self.client.get(ROOT+"bookings", {"status": "EXPIRED"}).json()["total"], 1)
        for _ in range(2):
            call_command("expire_bookings", verbosity=0)
        read = self.post().json()
        self.assertEqual((read["booking"]["status"], read["payment"]["status"], read["payment"]["receivedAmountVnd"]),
                         ("EXPIRED", "NEEDS_REVIEW", 1000))
        self.assertEqual(BookingEvent.objects.filter(kind="EXPIRED").count(), 1)
        self.assertFalse(services.confirm_matched_payment(b["id"], 120000))

    def test_owner_scope_staff_and_private_json(self):
        b = self.create()
        owner_detail = "bookings/" + b["id"]
        admin_detail = "admin/" + owner_detail
        user2 = User.objects.create_user("other@example.test")
        self.client.force_login(user2)
        self.assertEqual(self.client.get(ROOT+"bookings").json()["total"], 0)
        for url in [owner_detail, "payments/booking/"+b["id"]+"/status"]:
            self.assertEqual(self.client.get(ROOT+url).status_code, 404)
        self.assertEqual(self.post(owner_detail+"/cancel", {"reason": "Yêu cầu hủy"}).status_code, 404)
        self.assertEqual(self.post().json()["code"], "INSUFFICIENT_CAPACITY")
        self.assertEqual(self.client.get(ROOT+admin_detail).status_code, 403)
        staff = User.objects.create_user("staff@example.test", role="STAFF", permissions=["STAFF_PAYMENT_VIEW"])
        self.client.force_login(staff)
        self.assertEqual(self.post(admin_detail+"/notes", {"content": "private-note"}).status_code, 403)
        staff.permissions = ["STAFF_BOOKING"]
        staff.save()
        staff.refresh_from_db()  # PostgreSQL increments auth_version on a permissions change.
        self.client.force_login(staff)
        response = self.post(admin_detail+"/notes", {"content": "private-note"})
        self.assertEqual(response.status_code, 200, response.content)
        note = response.json()
        self.assertEqual(note["supportNotes"][0]["content"], "private-note")
        self.assertIsNone(self.client.get(ROOT+admin_detail).json()["payment"])
        staff.role = "ADMIN"
        staff.save()
        staff.refresh_from_db()
        self.client.force_login(staff)
        self.assertIsNotNone(self.client.get(ROOT+admin_detail).json()["payment"])
        self.assertEqual(self.post(admin_detail+"/cancel", {"reason": "private-reason"}).json()["status"], "CANCELLED")
        self.assertEqual(AuditEntry.objects.filter(target_type="BOOKING").count(), 2)
        self.client.force_login(self.user)
        for r in [self.client.get(ROOT+"bookings"), self.client.get(ROOT+owner_detail),
                  self.client.get(ROOT+"payments/booking/"+b["id"]+"/status"), self.post()]:
            self.assertEqual(r.status_code, 200)
            self.assertNotIn("private-", json.dumps(r.json()))
        self.client.logout()
        self.assertEqual(self.client.get(ROOT+"bookings").status_code, 401)

    def test_csrf_and_preflight(self):
        c = APIClient(enforce_csrf_checks=True)
        c.force_login(self.user)
        r = c.options(ROOT+"bookings", HTTP_ORIGIN="http://localhost:5173",
                      HTTP_ACCESS_CONTROL_REQUEST_METHOD="POST", HTTP_ACCESS_CONTROL_REQUEST_HEADERS="idempotency-key,x-csrftoken")
        self.assertIn("idempotency-key", r["Access-Control-Allow-Headers"])
        self.assertEqual(r["Access-Control-Allow-Origin"], "http://localhost:5173")
        self.assertEqual(c.post(ROOT+"bookings", self.req, format="json", HTTP_IDEMPOTENCY_KEY="request-1").status_code, 403)


class RaceTests(TransactionTestCase):
    def setUp(self):
        self.svc = service_fixture()
        self.users = [User.objects.create_user(f"race{i}@example.test") for i in range(2)]
        self.req = request_for(self.svc)

    def race(self, *calls):
        barrier = Barrier(len(calls))
        def worker(fn):
            close_old_connections()
            try:
                connection.ensure_connection()
                barrier.wait(timeout=10)
                return fn()
            except Problem as exc:
                return exc.detail["code"]
            finally:
                connection.close()
        with ThreadPoolExecutor(len(calls)) as pool:
            futures = [pool.submit(worker, fn) for fn in calls]
            return [f.result(timeout=15) for f in futures]

    def make(self, i):
        return services.create(self.users[i], self.req, self.req["idempotencyKey"])[1]

    def test_last_seat_first_reservation_independent_connections(self):
        self.assertEqual(connection.vendor, "postgresql")
        self.assertCountEqual(self.race(lambda: self.make(0), lambda: self.make(1)), [True, "INSUFFICIENT_CAPACITY"])
        self.assertEqual(ServiceReservation.objects.count(), 1)

    def test_concurrent_retries(self):
        self.assertCountEqual(self.race(lambda: self.make(0), lambda: self.make(0)), [True, False])
        self.assertEqual((Booking.objects.count(), Payment.objects.count(), ServiceReservation.objects.count()), (1, 1, 1))

    def test_expiry_cancel_and_confirmation_race(self):
        self.make(0)
        b = Booking.objects.get()
        ServiceReservation.objects.update(expires_at=timezone.now()-timedelta(seconds=1))
        self.race(services.expire_batch, lambda: services.cancel(self.users[0], b.pk, "Xin hủy đơn"),
                  lambda: services.confirm_matched_payment(b.pk, b.total))
        self.assertEqual((b.reservation.status, b.payment.status), ("EXPIRED", "FAILED"))
        self.assertEqual(BookingEvent.objects.filter(kind="EXPIRED").count(), 1)

    def test_confirmation_commit_crossing_deadline_cannot_oversell(self):
        self.make(0)
        b = Booking.objects.get()
        cutoff = timezone.now() + timedelta(seconds=2)
        ServiceReservation.objects.update(expires_at=cutoff)
        confirmed, release = Event(), Event()

        def confirm():
            try:
                with transaction.atomic():
                    self.assertTrue(services.confirm_matched_payment(b.pk, b.total))
                    confirmed.set()
                    self.assertTrue(release.wait(10))
            finally:
                connection.close()

        with ThreadPoolExecutor(1) as pool:
            result = pool.submit(confirm)
            try:
                self.assertTrue(confirmed.wait(5))
                sleep(max(0, (cutoff - timezone.now()).total_seconds()))
                # At cutoff other connections still see an expired hold. All allocators
                # must wait for confirmation to commit before recomputing availability.
                with self.assertRaises(OperationalError), transaction.atomic():
                    TravelService.objects.select_for_update(nowait=True).get(pk=self.svc.pk)
            finally:
                release.set()
            result.result(timeout=5)
        with self.assertRaises(Problem) as refused:
            self.make(1)
        self.assertEqual(refused.exception.detail["code"], "INSUFFICIENT_CAPACITY")
        self.assertEqual(availability(self.svc.pk, self.req["serviceDate"])["bookedGuests"], 1)

    def test_cancel_races_verified_confirmation(self):
        self.make(0)
        b = Booking.objects.get()
        self.race(lambda: services.confirm_matched_payment(b.pk, b.total),
                  lambda: services.cancel(self.users[0], b.pk, "Xin hủy đơn"))
        result = (b.reservation.status, b.payment.status, b.payment.received)
        self.assertIn(result, [("CONFIRMED", "PAID", b.total), ("CANCELLED", "FAILED", 0)])
        self.assertFalse(services.confirm_matched_payment(b.pk, b.total))
        if b.payment.status == "PAID":
            with self.assertRaises(Problem):
                services.cancel(self.users[0], b.pk, "Yêu cầu hủy")
