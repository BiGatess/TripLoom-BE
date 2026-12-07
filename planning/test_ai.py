import json
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Event
from unittest.mock import patch
from uuid import uuid4

from django.db import connection
from django.test import TestCase, TransactionTestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from accounts.errors import Problem
from accounts.models import User
from feedback.tests import place
from . import chat, gemini, usage
from .models import AIInvocation, ChatTurn, Conversation, Itinerary, TripRequest


@override_settings(GEMINI_API_KEY="fixture", AI_PROVIDER="gemini")
class GeminiContractTests(TestCase):
    def test_response_validation_and_failure_statuses(self):
        with patch("planning.gemini.http.client.HTTPSConnection") as factory:
            response = factory.return_value.getresponse.return_value
            for status, expected in [(400,503),(401,503),(403,503),(404,503),(429,429),(503,503)]:
                response.status = status
                with self.assertRaises(Problem) as error:
                    gemini.GeminiProvider().chat({"question":"test"})
                self.assertEqual(error.exception.status_code, expected)
            response.status = 200
            for raw in [b"not-json", b'{"candidates":[]}', b"{}", b"x"*400001]:
                response.read.return_value = raw
                with self.assertRaises(Problem) as error:
                    gemini.GeminiProvider().chat({})
                self.assertEqual(error.exception.status_code, 502)
            factory.return_value.getresponse.side_effect = TimeoutError
            with self.assertRaises(Problem) as error:
                gemini.GeminiProvider().chat({})
            self.assertEqual(error.exception.status_code, 503)
            self.assertEqual(factory.return_value.request.call_count, 11)

    def test_wrong_date_and_unsatisfied_constraint(self):
        with patch("planning.gemini.request_json", return_value={"issue":"", "days":[{"date":"2000-01-01","activities":[]}]}) as provider:
            with self.assertRaises(Problem) as err:
                gemini.schedule({}, [], ["2027-03-01"])
            self.assertEqual(err.exception.status_code, 502)
            provider.return_value = {"issue":"cannot satisfy", "days":[]}
            with self.assertRaises(Problem) as err:
                gemini.schedule({}, [], ["2027-03-01"])
            self.assertEqual(err.exception.status_code, 422)


class ChatTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user("member@example.test")
        self.other = User.objects.create_user("other@example.test")
        self.client = APIClient()
        self.client.force_login(self.owner)
        self.url = "/api/v1/chat/conversations"
        self.dest = place()
        self.req = TripRequest.objects.create(owner=self.owner, region=self.dest.region, start_date=timezone.localdate(),
                          party_size=2, days_count=1, budget_vnd=500000, pace="SLOW")
        self.it = Itinerary.objects.create(request=self.req, title="Thử nghiệm", is_draft=False,
                 start_date=self.req.start_date, days=[{"dayNumber":1,"date":self.req.start_date.isoformat(),"activities":[]}])
        self.conv = self.post(self.url, {"itineraryId":self.it.pk}, 201)
        self.send_url = f'{self.url}/{self.conv["id"]}/messages'
        self.message = {"content":"Tham quan ngày 1", "clientMessageId":str(uuid4())}

    def post(self, path, body, expected=200):
        result = self.client.post(path, body, format="json")
        self.assertEqual(result.status_code, expected, result.content[:300])
        return result.json()

    @patch("planning.providers.get_provider")
    def test_history_retry_and_idempotency(self, factory):
        provider = factory.return_value
        provider.chat.side_effect = Problem(503,"AI_ERROR","Gemini tạm ngắt.")
        error = self.post(self.send_url,self.message,503)
        key = error["meta"]["failedUserMessageId"]
        replay = self.post(self.send_url,self.message)
        self.assertEqual(len(replay["messages"]), 1)
        self.assertEqual(replay["messages"][0]["status"], "ERROR")
        provider.chat.side_effect = None
        provider.chat.return_value = "Gợi ý <script> từ dữ liệu thử."
        retry = f"{self.send_url}/{key}/retry"
        self.assertEqual(self.post(retry,{})["messages"], self.post(retry,{})["messages"])
        self.assertEqual(provider.chat.call_count, 2)
        self.assertEqual(self.post(self.send_url,self.message)["messages"][0]["id"], key)
        self.post(self.send_url,{**self.message,"content":"khác"},409)
        self.post(self.send_url,{"content":"Hỏi tiếp của mail@demo.test","clientMessageId":str(uuid4())})
        context = provider.chat.call_args.args[0]
        self.assertEqual(len(context["history"]),1)
        self.assertNotIn("mail@demo.test",json.dumps(context))
        self.assertNotIn(str(self.owner.pk),json.dumps(context))
        self.assertEqual(context["trip"]["days"][0]["dayNumber"],1)
        self.assertEqual(len(self.client.get(self.url).json()[0]["messages"]),4)
        self.assertEqual(ChatTurn.objects.count(),2)

    def test_ownership_expiry_and_detachment(self):
        self.assertEqual(self.post(self.url, {"itineraryId":self.it.pk},201)["id"], self.conv["id"])
        self.client.force_login(self.other)
        self.assertEqual(self.client.get(self.url).json(),[])
        self.post(self.url, {"itineraryId":self.it.pk},404)
        self.post(self.send_url,self.message,404)
        self.post(self.send_url+"/"+str(uuid4())+"/retry",{},404)
        self.client.force_login(self.owner)
        Itinerary.objects.filter(pk=self.it.pk).update(deleted_at=timezone.now())
        self.assertFalse(self.client.get(self.url).json()[0]["itineraryLinked"])
        self.client.logout()
        self.assertEqual(self.client.get(self.url).status_code,401)

    @override_settings(AI_CALLS_PER_MINUTE=1)
    def test_quota_timeout_and_stale_results(self):
        lease = usage.begin(self.owner,"generate")
        self.post(self.send_url,self.message,409)
        AIInvocation.objects.filter(pk=lease.pk).update(deadline=timezone.now()-timedelta(seconds=1))
        self.post(self.send_url,self.message,429)
        self.assertFalse(ChatTurn.objects.exists())
        with self.assertRaises(Problem):
            usage.accept(lease)

    @patch("planning.providers.get_provider")
    def test_context_change_during_reply(self, factory):
        def change(context):
            Itinerary.objects.filter(pk=self.it.pk).update(version=2)
            return "Phản hồi cũ"
        factory.return_value.chat.side_effect = change
        self.post(self.send_url,self.message,409)
        self.assertFalse(ChatTurn.objects.get().answer)

    def test_validation_and_context_limits(self):
        for change in [{"content":""},{"content":"x"*2001},{"ownerId":"spoof"},{"clientMessageId":"x"}]:
            self.post(self.send_url, {**self.message,**change},400)
        with patch("planning.providers.get_provider") as provider:
            provider.return_value.chat.return_value = "Đã trả lời."
            for i in range(8):
                self.post(self.send_url, {"content":f"Câu hỏi số {i}","clientMessageId":str(uuid4())})
            self.assertEqual(len(provider.return_value.chat.call_args.args[0]["history"]),6)


class ChatParallelTests(TransactionTestCase):
    def test_no_duplicate_provider_calls(self):
        actor = User.objects.create_user("parallel-chat@example.test")
        conv = Conversation.objects.create(owner=actor)
        key = uuid4()
        started, release = Event(), Event()

        def answer(context):
            self.assertFalse(connection.in_atomic_block)
            started.set()
            self.assertTrue(release.wait(5))
            return "Hoàn tất"

        def send():
            try:
                return chat.send(actor, conv.pk, client_id=key, question="Đi đâu?")
            finally:
                connection.close()
        with patch("planning.providers.get_provider") as provider, ThreadPoolExecutor(1) as pool:
            provider.return_value.chat.side_effect = answer
            future = pool.submit(send)
            self.assertTrue(started.wait(5))
            try:
                self.assertEqual(chat.send(actor,conv.pk,client_id=key,question="Đi đâu?")["messages"][0]["status"], "PENDING")
                with self.assertRaises(Problem):
                    chat.send(actor,conv.pk,client_id=uuid4(),question="Câu thứ hai")
            finally:
                release.set()
            self.assertEqual(len(future.result(10)["messages"]),2)
            self.assertEqual(provider.return_value.chat.call_count,1)
        self.assertEqual(ChatTurn.objects.count(),1)
