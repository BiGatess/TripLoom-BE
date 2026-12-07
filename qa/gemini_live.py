"""Explicit live smoke test. Uses synthetic records in Django's disposable PostgreSQL test DB."""
import os
from time import sleep
from datetime import timedelta
from unittest import skipUnless
from uuid import uuid4

from django.test import TransactionTestCase
from django.utils import timezone
from rest_framework.test import APIClient

from accounts.models import User
from feedback.tests import place
from planning.models import AIInvocation, Itinerary


@skipUnless(os.getenv("TRIPLOOM_TEST_GEMINI_LIVE") == "1", "Opt in to real Gemini calls")
class LiveGeminiTests(TransactionTestCase):
    def test_generate_preview_apply_and_chat(self):
        dest = place()
        dest.estimated_cost_vnd = 10000
        dest.save()
        client = APIClient()
        client.force_login(User.objects.create_user("gemini-live@example.test"))

        def post(path, body, status=200):
            response = client.post("/api/v1/" + path, body, format="json")
            if response.status_code == 503 and "tạm thời" in response.json().get("message",""):
                # One explicit retry of a provider-unavailable response in this opt-in live check.
                sleep(2)
                failed = response.json().get("meta", {}).get("failedUserMessageId")
                retry_path = path + "/" + failed + "/retry" if failed else path
                response = client.post("/api/v1/" + retry_path, {} if failed else body, format="json")
            self.assertEqual(response.status_code, status, response.json().get("message", "") if isinstance(response.json(), dict) else "")
            return response.json()

        trip = post("trip-requests", {"region": dest.region, "startDate": timezone.localdate()+timedelta(days=3),
                    "daysCount": 1, "partySize": 2, "pace": "SLOW", "budgetVnd": 200000,
                    "categoryIds": [dest.category_id]}, 201)
        plan = post("trip-requests/"+trip["id"]+"/generate-draft", {"selectedDestinationIds": [dest.pk]})
        self.assertEqual(plan["totalEstimatedCostVnd"], 20000)
        day = plan["days"][0]
        self.assertIn(dest.pk, [a["destinationId"] for a in day["activities"]])
        path = "itineraries/"+plan["id"]+"/days/1/"
        preview = post(path+"regenerate-preview", {"prompt":"Chuyển giờ tham quan sang buổi chiều.", "expectedVersion":1})
        self.assertEqual(Itinerary.objects.get(pk=plan["id"]).days[0], day)
        changed = post(path+"apply-preview", {"activities":preview["afterActivities"], "expectedVersion":1})
        self.assertEqual(changed["days"][0]["activities"], preview["afterActivities"])
        conv = post("chat/conversations", {"itineraryId":plan["id"]}, 201)
        for index, question in enumerate(["Ngày 1 có địa điểm nào?", "Chi phí tham quan của cả nhóm tại điểm đó là bao nhiêu?"]):
            conv = post("chat/conversations/"+conv["id"]+"/messages", {"content":question, "clientMessageId":str(uuid4())})
            self.assertEqual(len(conv["messages"]), 2*(index+1))
            self.assertTrue(conv["messages"][-1]["content"].strip())
        self.assertEqual(AIInvocation.objects.filter(outcome="OK").count(), 4)
