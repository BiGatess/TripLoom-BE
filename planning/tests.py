from datetime import timedelta
from unittest.mock import patch
from uuid import uuid4

from django.test import TestCase, TransactionTestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from accounts.models import User
from catalog.models import ServiceReservation, TravelService
from feedback.tests import place

from .models import DayPreview, DestinationReference, Itinerary, TripRequest

ROOT = "/api/v1/"


class TestProvider:
    """Fixture only. Returns proposals, without authority over ID, date, price or owner."""

    def generate(self, criteria, candidates):
        return [[{**self.activity(candidates), "title": "Thăm đình làng" if day == 0 else f"Tìm hiểu di sản ngày {day+1}"}]
                for day in range(criteria["daysCount"])]

    def preview(self, criteria, candidates, day, prompt):
        return [{**self.activity(candidates), "title": "Chương trình sau xem trước"}]

    @staticmethod
    def activity(candidates):
        return {
            "type": "DESTINATION",
            "destinationId": candidates[0]["id"],
            "title": "Thăm đình làng",
            "startTime": "08:00",
            "endTime": "09:00",
            "notes": "",
        }


@override_settings(GEMINI_API_KEY="")
class PlanningTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("trip@example.test")
        self.other = User.objects.create_user("other@example.test")
        self.dest = place()
        self.dest.estimated_cost_vnd = 50000
        self.dest.save()
        self.client = APIClient()
        self.client.force_login(self.user)
        self.body = {
            "region": "Đà Nẵng",
            "startDate": "2027-04-30",
            "daysCount": 2,
            "partySize": 3,
            "budgetVnd": 600000,
            "categoryIds": [self.dest.category_id],
            "pace": "SLOW",
            "budgetScopeNote": "tất cả",
        }
        self.req = self.send("trip-requests", self.body, status=201)
        self.trip = "trip-requests/" + self.req["id"]
        self.note = {
            "dayNumber": 1,
            "type": "REST_NOTE",
            "destinationId": None,
            "title": "Nghỉ trưa",
            "startTime": "12:00",
            "endTime": "13:00",
            "estimatedGroupCostVnd": None,
            "notes": "",
        }

    def send(self, path, data=None, method="post", status=200):
        response = getattr(self.client, method)(ROOT + path, data or {}, format="json")
        self.assertEqual(response.status_code, status, (path, response.content[:400]))
        return response.json() if status != 204 else None

    def draft(self):
        with patch("planning.providers.get_provider", return_value=TestProvider()):
            draft = self.send(self.trip + "/generate-draft")
        self.path = "itineraries/" + draft["id"]
        return draft

    def test_criteria_recommendations_and_denials(self):
        self.assertEqual(self.req["endDate"], "2027-05-01")
        self.assertNotEqual(self.req["budgetScopeNote"], "tất cả")
        rec = self.send(self.trip + "/recommendations", method="get")["recommendations"][0]
        self.assertEqual(rec["estimatedGroupCostVnd"], 150000)
        self.assertTrue(any("sở thích" in r for r in rec["matchReasons"]))
        for bad in (
            {"daysCount": 15},
            {"partySize": 0},
            {"budgetVnd": -1},
            {"startDate": "2027-02-31"},
            {"endDate": "2099-01-01"},
            {"pace": "X"},
            {"categoryIds": ["fake"]},
            {"owner": "spoof"},
        ):
            self.send("trip-requests", {**self.body, **bad}, status=400)
        self.dest.status = "HIDDEN"
        self.dest.save()
        self.assertEqual(self.send(self.trip + "/recommendations", method="get")["recommendations"], [])
        self.send(self.trip + "/generate-draft", {"selectedDestinationIds": [self.dest.pk]}, status=400)
        self.client.force_login(self.other)
        self.send(self.trip + "/recommendations", method="get", status=404)
        self.send(self.trip + "/generate-draft", status=404)
        self.client.logout()
        self.send("trip-requests", self.body, status=401)

    def test_provider_missing_failure_invalid_and_retries(self):
        self.assertEqual(self.send(self.trip + "/generate-draft", status=503)["code"], "AI_ERROR")
        with patch("planning.providers.get_provider") as factory:
            provider = factory.return_value
            provider.generate.side_effect = TimeoutError()
            self.send(self.trip + "/generate-draft", status=503)
            provider.generate.side_effect = None
            item = TestProvider.activity([{"id": self.dest.pk}])
            for schedule in (
                [],
                [[], []],
                [[{**item, "price": 0}], [item]],
                [[{**item, "destinationId": "fake"}], [item]],
                [[item, item], [item]],
            ):
                provider.generate.return_value = schedule
                self.assertEqual(self.send(self.trip + "/generate-draft", status=502)["code"], "AI_ERROR")
        self.assertFalse(Itinerary.objects.exists())
        first = self.draft()
        self.assertEqual(self.send(self.trip + "/generate-draft")["id"], first["id"])
        self.assertEqual(Itinerary.objects.count(), 1)
        self.assertEqual(self.send("itineraries", method="get")["total"], 0)

    def test_ai_budget_order_and_duplicate_visits(self):
        item = TestProvider.activity([{"id":self.dest.pk}])
        rest = {**item, "type":"REST_NOTE", "destinationId":None, "startTime":"13:00", "endTime":"14:00"}
        with patch("planning.providers.get_provider") as factory:
            for invalid in [[[item], [item]], [[rest, item], [item]], [[rest], [item]]]:
                factory.return_value.generate.return_value = invalid
                self.send(self.trip + "/generate-draft", status=502)
            self.dest.estimated_cost_vnd = 600000
            self.dest.save()
            factory.return_value.generate.return_value = [[item], [{**item, "title":"Nội dung khác"}]]
            self.send(self.trip + "/generate-draft", status=422)
        self.assertFalse(Itinerary.objects.exists())

    def test_preview_replay_avoids_second_call(self):
        draft = self.draft()
        url = self.path + "/days/2/regenerate-preview"
        data = {"expectedVersion":draft["version"], "prompt":"Tham quan muộn"}
        with patch("planning.providers.get_provider", return_value=TestProvider()) as factory:
            first = self.send(url, data)
            self.assertEqual(self.send(url, data), first)
            self.assertEqual(factory.call_count, 1)

    def test_edits_version_order_clone_discard_and_delete(self):
        row = self.draft()
        self.send(
            self.path + "/activities", {**self.note, "expectedVersion": 1, "startTime": "08:15"}, status=400
        )
        row = self.send(self.path + "/activities", {**self.note, "expectedVersion": 1})
        act = row["days"][0]["activities"][-1]
        self.assertTrue(row["hasUnknownCostItems"])
        self.send(self.path + "/activities", {**self.note, "expectedVersion": 1}, status=409)
        self.send(
            self.path + "/activities",
            {**self.note, "expectedVersion": 2, "id": act["id"], "dayNumber": 2},
            status=404,
        )
        self.send(self.path + "/activities", {**self.note, "expectedVersion": 2, "dayNumber": 4}, status=400)
        path = self.path + "/activities/" + act["id"]
        row = self.send(path, {"action": "MOVE_UP", "expectedVersion": 2, "dayNumber": 1}, "patch")
        self.assertEqual(row["days"][0]["activities"][0]["id"], act["id"])
        row = self.send(path, {"action": "DELETE", "expectedVersion": 3, "dayNumber": 1}, "patch")
        self.assertEqual(row["totalEstimatedCostVnd"], 300000)
        saved = self.send(self.path + "/save", {"expectedVersion": 4, "title": "Đi Huế"})
        self.assertFalse(saved["isDraft"])
        edit = self.send(self.path + "/activities", {**self.note, "expectedVersion": 5})
        official = self.send("itineraries", method="get")["items"][0]
        self.assertEqual(official["days"], saved["days"])
        self.assertEqual(official["updatedAt"], saved["updatedAt"])
        self.assertTrue(edit["hasUnsavedChanges"])
        clone = self.send(
            self.path + "/clone", {"title": "Bản sao", "newStartDate": "2028-02-29"}, status=201
        )
        self.assertEqual(clone["endDate"], "2028-03-01")
        self.assertFalse(clone["isDraft"])
        self.assertNotEqual(clone["days"][0]["activities"][0]["id"], saved["days"][0]["activities"][0]["id"])
        self.assertEqual(len(clone["days"][0]["activities"]), 1)
        self.send(self.path + "/discard-draft", {"expectedVersion": 5}, status=409)
        self.assertEqual(
            self.send(self.path + "/discard-draft", {"expectedVersion": 6})["days"], saved["days"]
        )
        service = TravelService.objects.create(
            name="Tour", destination=self.dest, price_per_guest_vnd=25000, max_daily_capacity=3
        )
        reservation = ServiceReservation.objects.create(
            service=service, service_date=timezone.localdate(), guest_count=1, status="CONFIRMED"
        )
        self.send(self.path, {"expectedVersion": 7}, "delete", 204)
        self.send(self.path, method="get", status=404)
        self.assertEqual(self.send("itineraries", method="get")["total"], 1)
        self.assertTrue(ServiceReservation.objects.filter(pk=reservation.pk).exists())
        self.assertTrue(DestinationReference.objects.filter(itinerary_id=saved["id"]).exists())

    def test_preview_integrity_scope_and_saved_baseline(self):
        draft = self.draft()
        self.send(self.path + "/save", {"expectedVersion": 1})
        url = self.path + "/days/2/"
        self.send(url + "regenerate-preview", {"prompt": "Đổi lịch"}, status=503)
        with patch("planning.providers.get_provider", return_value=TestProvider()):
            preview = self.send(url + "regenerate-preview", {"prompt": "Đổi lịch", "expectedVersion": 2})
        before = self.send(self.path, method="get")
        self.assertEqual(before["days"], draft["days"])
        self.assertFalse(before["hasUnsavedChanges"])
        apply = {"expectedVersion": 2, "activities": preview["afterActivities"]}
        self.send(url + "apply-preview", {**apply, "activities": []}, status=409)
        self.send(self.path + "/days/1/apply-preview", apply, status=409)
        self.client.force_login(self.other)
        for api, method, body in [
            (self.path, "get", {}),
            (self.path, "delete", {}),
            (url + "apply-preview", "post", apply),
            (self.path + "/save", "post", {"expectedVersion": 2}),
            (self.path + "/clone", "post", {"title": "Sao chép"}),
            (self.path + "/activities", "post", {**self.note, "expectedVersion": 2}),
            (
                self.path + "/activities/" + str(uuid4()),
                "patch",
                {"action": "DELETE", "dayNumber": 1, "expectedVersion": 2},
            ),
            (self.path + "/discard-draft", "post", {}),
            (url + "regenerate-preview", "post", {"prompt": "test"}),
        ]:
            self.send(api, body, method, 404)
        self.assertEqual(self.send("itineraries", method="get")["total"], 0)
        self.client.force_login(self.user)
        pending = self.send(url + "apply-preview", apply)
        self.assertEqual(pending["days"][1]["activities"], apply["activities"])
        self.assertFalse(DayPreview.objects.exists())
        self.assertEqual(self.send("itineraries", method="get")["items"][0]["days"], before["days"])
        self.send(url + "apply-preview", apply, status=409)
        official = self.send(self.path + "/save", {"expectedVersion": 3})
        self.assertEqual(official["days"], pending["days"])

    def test_preview_rechecks_catalog_and_revision(self):
        draft = self.draft()
        url = self.path + "/days/1/"
        with patch("planning.providers.get_provider", return_value=TestProvider()):
            preview = self.send(url + "regenerate-preview", {"prompt": "Chọn lại địa điểm"})
        apply = {"expectedVersion": 1, "activities": preview["afterActivities"]}
        self.dest.estimated_cost_vnd += 1
        self.dest.save()
        self.send(url + "apply-preview", apply, status=409)
        self.dest.status = "HIDDEN"
        self.dest.save()
        self.send(url + "apply-preview", apply, status=400)
        self.assertEqual(self.send(self.path, method="get")["days"], draft["days"])
        self.assertEqual(Itinerary.objects.get().version, 1)

    def test_deadline_authoritative_and_catalog_cost(self):
        row = self.draft()
        original = row["draftExpiresAt"]
        self.assertEqual(self.send(self.path + "/discard-draft")["draftExpiresAt"], original)
        item = {
            **self.note,
            "type": "DESTINATION",
            "destinationId": self.dest.pk,
            "estimatedGroupCostVnd": 1,
            "expectedVersion": 1,
        }
        edit = self.send(self.path + "/activities", item)
        self.assertEqual(edit["days"][0]["activities"][-1]["estimatedGroupCostVnd"], 150000)
        self.assertEqual(edit["draftExpiresAt"], original)
        Itinerary.objects.update(expires_at=timezone.now() - timedelta(seconds=1))
        self.send(self.path, method="get", status=410)
        self.send(self.path + "/save", {"expectedVersion": 2}, status=410)
        new = self.draft()
        self.send(self.path + "/save", {"expectedVersion": 1})
        self.send(self.path + "/activities", {**self.note, "expectedVersion": 2})
        Itinerary.objects.filter(pk=new["id"]).update(expires_at=timezone.now() - timedelta(seconds=1))
        listed = self.send("itineraries", method="get")["items"][0]
        self.assertEqual(listed["version"], 4)
        restored = self.send(self.path, method="get")
        self.assertEqual(restored["days"], new["days"])
        self.assertEqual(restored["version"], 4)
        self.assertIsNone(restored["draftExpiresAt"])


class ConcurrentPlanning(TransactionTestCase):
    def test_simultaneous_generation_and_updates(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier

        from django.db import connection

        from accounts.errors import Problem

        from . import generation, itineraries

        user = User.objects.create_user("parallel@example.test")
        place()
        req = TripRequest.objects.create(
            owner=user,
            region="Đà Nẵng",
            start_date=timezone.localdate(),
            days_count=1,
            party_size=2,
            budget_vnd=0,
            pace="SLOW",
        )
        from threading import Event
        started, release = Event(), Event()

        class PausedProvider(TestProvider):
            def generate(self, criteria, candidates):
                if connection.in_atomic_block:
                    raise AssertionError("Provider called within a database transaction")
                started.set()
                if not release.wait(8):
                    raise AssertionError("Caller did not release provider")
                return super().generate(criteria, candidates)

        def generate_once():
            try:
                return generation.generate(user, req.pk, [])["id"]
            finally:
                connection.close()

        with patch("planning.providers.get_provider", return_value=PausedProvider()) as provider, ThreadPoolExecutor(2) as pool:
            future = pool.submit(generate_once)
            self.assertTrue(started.wait(5))
            try:
                with self.assertRaises(Problem) as error:
                    generation.generate(user, req.pk, [])
                self.assertEqual(error.exception.status_code, 409)
            finally:
                release.set()
            first = future.result(timeout=10)
            self.assertEqual(generation.generate(user, req.pk, [])["id"], first)
            self.assertEqual(provider.call_count, 1)
        ids = [first]
        self.assertEqual(Itinerary.objects.count(), 1)
        ready = Barrier(2)

        def edit_once():
            try:
                ready.wait(timeout=10)
                itineraries.save(user, ids[0], {"expectedVersion": 1})
                return 200
            except Problem as error:
                return error.status_code
            finally:
                connection.close()

        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(edit_once) for _ in range(2)]
            self.assertEqual(sorted(f.result(timeout=15) for f in futures), [200, 409])
        self.assertEqual(Itinerary.objects.get().version, 2)
