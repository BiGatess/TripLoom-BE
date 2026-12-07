import json
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier, Event
from unittest.mock import patch

from django.core import mail
from django.db import IntegrityError, close_old_connections, connection, transaction
from django.test import TestCase, TransactionTestCase, override_settings
from django.utils import timezone
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.test import APIClient, APIRequestFactory, force_authenticate
from rest_framework.views import APIView

from accounts.access import STAFF_PERMISSIONS, StaffModuleAccess
from accounts.errors import Problem
from accounts.models import OtpBucket, OtpChallenge, User
from accounts.tests import mail_code
from . import services
from .models import AuditEntry, StaffRecord

ROOT = "/api/v1/"
STAFF = "admin/staff"
EMAIL = "nhanvien@example.test"
SECRET = "MyStaffPassword42"
FORM = dict(email=EMAIL.upper(), staffCode="nv_101", fullName="Nguyễn Minh", phone="0900000001",
            notes="Ghi chú nội bộ", permissions=["STAFF_PAYMENT_VIEW"])
MEMORY = "django.core.mail.backends.locmem.EmailBackend"


@override_settings(EMAIL_BACKEND=MEMORY)
class StaffAPI(TestCase):
    def setUp(self):
        self.admin = User.objects.create_superuser("admin@example.test", SECRET, full_name="Quản trị")
        self.client = self.browser(self.admin)

    def browser(self, user=None):
        client = APIClient(enforce_csrf_checks=True)
        if user:
            client.force_login(user)
        client.get(ROOT + "auth/session")
        return client

    def request(self, method, path, data=None, client=None):
        client = client or self.client
        if method == "get":
            return client.get(ROOT + path, data or {})
        return getattr(client, method)(ROOT + path, data or {}, format="json",
                                       HTTP_ORIGIN="http://localhost:5173",
                                       HTTP_X_CSRFTOKEN=client.cookies["csrftoken"].value)

    def invite(self, **overrides):
        response = self.request("post", STAFF, {**FORM, **overrides})
        self.assertEqual(response.status_code, 201)
        return response.json()["staff"]

    def activate(self, code):
        return self.request("post", "auth/staff/activate", dict(email=EMAIL, code=code,
                            password=SECRET, confirmPassword=SECRET), client=self.browser())

    def lock(self, record, action):
        return self.request("post", f"{STAFF}/{record['id']}/lock-state", dict(action=action,
                            reason="Theo yêu cầu", expectedUpdatedAt=record["updatedAt"]))

    def test_invitation_fields_conflicts_and_validation(self):
        for extra in ({"role":"ADMIN"}, {"password":SECRET}, {"permissions":["STAFF_DELETE"]},
                      {"staffCode":"ab"}, {"email":"invalid"}, {"phone":"0"*21}, {"notes":"x"*1001}):
            self.assertEqual(self.request("post", STAFF, {**FORM, **extra}).status_code, 400)
        record = self.invite()
        user = User.objects.get(pk=record["id"])
        self.assertFalse(user.has_usable_password())
        self.assertEqual((record["email"], record["staffCode"], record["status"]), (EMAIL, "NV_101", "INVITED"))
        self.assertEqual(record["emailDeliveryStatus"], "SENT")
        self.assertIsNotNone(record["lastActivationSentAt"])
        self.assertEqual(mail.outbox[0].to, [EMAIL])
        for overrides in ({}, {"email":"another@example.test"}, {"staffCode":"NV-102"}, {"email":self.admin.email}):
            self.assertEqual(self.request("post", STAFF, {**FORM, **overrides}).status_code, 409)
        self.assertEqual(StaffRecord.objects.count(), 1)
        self.assertEqual(len(mail.outbox), 1)
        with self.assertRaises(IntegrityError), transaction.atomic():
            StaffRecord.objects.filter(pk=user.pk).update(code="NV_999")
        with self.assertRaises(IntegrityError), transaction.atomic():
            User.objects.filter(pk=user.pk).update(email="changed@example.test")
        with self.assertRaises(IntegrityError), transaction.atomic():
            AuditEntry.objects.update(reason="Thay đổi lịch sử")
        with self.assertRaises(IntegrityError), transaction.atomic():
            AuditEntry.objects.all().delete()

    def test_unauthorized_and_forbidden_on_every_admin_route(self):
        member = User.objects.create_user("member@example.test", SECRET, full_name="Member")
        record = self.invite()
        worker = User.objects.get(pk=record["id"])
        self.activate(mail_code())
        worker.refresh_from_db()
        url = STAFF + "/" + record["id"]
        for client, expected in [(self.browser(),401), (self.browser(member),403), (self.browser(worker),403)]:
            for method, route in [("get",STAFF),("post",STAFF),("get",url),("put",url),
                                  ("put",url+"/permissions"),("post",url+"/lock-state"),
                                  ("post",url+"/resend-activation"),("get","admin/audit-logs")]:
                self.assertEqual(self.request(method, route, client=client).status_code, expected)
        self.assertEqual(self.client.post(ROOT+STAFF, FORM, format="json").status_code, 403)
        self.assertEqual(self.browser().post(ROOT+"auth/staff/activate", {}, format="json").status_code, 403)
        self.assertEqual(self.request("delete", url).status_code, 405)
        self.assertEqual(self.request("post","admin/audit-logs").status_code, 405)

    def test_versioned_profile_and_audit_filter(self):
        record = self.invite()
        url = STAFF + "/" + record["id"]
        data = dict(fullName="Nhân Viên Mới", phone="0999", notes="PrivateNote", expectedUpdatedAt=record["updatedAt"])
        for key in ("email", "staffCode", "role", "permissions", "password"):
            self.assertEqual(self.request("put", url, {**data,key:"forbidden"}).status_code, 400)
        changed = self.request("put", url, data)
        self.assertEqual(changed.status_code, 200)
        self.assertEqual(changed.json()["fullName"], data["fullName"])
        self.assertEqual(self.request("put", url, data).status_code, 409)
        grant = {"permissions":["STAFF_BOOKING"],"reason":"Phân công mới","expectedUpdatedAt":record["updatedAt"]}
        self.assertEqual(self.request("put",url+"/permissions",grant).status_code,409)
        self.assertEqual(self.lock(record,"LOCK").status_code,409)
        self.assertEqual(self.request("get",STAFF+"/NV_101").json()["updatedAt"],changed.json()["updatedAt"])
        self.invite(email="other@example.test",staffCode="NV-102",permissions=[])
        page = self.request("get", STAFF, {"query":"người lạ","page":9}).json()
        self.assertEqual((page["total"],page["totalPages"],page["page"]),(0,1,1))
        for params in ({"query":"VIÊN MỚI"},{"query":"NV_101"},{"query":EMAIL},
                       {"permission":"STAFF_PAYMENT_VIEW","status":"INVITED"}):
            self.assertEqual([x["id"] for x in self.request("get",STAFF,params).json()["items"]],[record["id"]])
        self.assertEqual(self.request("get",STAFF,{"page_size":1,"page":2}).json()["items"][0]["id"],record["id"])
        self.assertEqual(self.request("get",STAFF,{"permission":"UNKNOWN"}).status_code,400)
        today = timezone.localdate().isoformat()
        logs = self.request("get","admin/audit-logs",{"target_id":record["id"],"target_type":"STAFF","from_date":today,
                            "to_date":today,"query":"Cập nhật","page_size":1}).json()
        self.assertEqual(logs["total"],1)
        entry = logs["items"][0]
        self.assertEqual((entry["actorId"],entry["targetId"],entry["action"]),(str(self.admin.pk),record["id"],"STAFF_UPDATED"))
        self.assertNotIn("PrivateNote",json.dumps(entry))
        self.assertEqual(self.request("get","admin/audit-logs",{"from_date":"2027-01-10","to_date":"2027-01-01"}).status_code,400)

    def test_activation_wrong_expired_used_and_wrong_purpose(self):
        record = self.invite()
        code = mail_code()
        wrong = "000000" if code != "000000" else "999999"
        for _ in range(4):
            self.assertEqual(self.activate(wrong).json()["code"],"OTP_INVALID")
        self.assertEqual(self.activate(wrong).json()["code"],"OTP_MAX_ATTEMPTS")
        self.assertEqual(self.activate(code).status_code,400)
        bucket = OtpBucket.objects.get(pk=EMAIL)
        t0 = bucket.last_sent_at
        with patch("accounts.otp.timezone.now", return_value=t0+timedelta(seconds=60)):
            response = self.request("post",f"{STAFF}/{record['id']}/resend-activation")
            self.assertEqual(response.status_code,200)
            code = mail_code()
            reset = dict(email=EMAIL,code=code,newPassword=SECRET,confirmPassword=SECRET)
            self.assertEqual(self.request("post","auth/password-reset/confirm",reset).status_code,400)
            self.assertEqual(self.request("post","auth/register/verify",dict(email=EMAIL,code=code)).status_code,400)
        with patch("accounts.otp.timezone.now", return_value=t0+timedelta(seconds=180)):
            self.assertEqual(self.activate(code).json()["code"],"OTP_EXPIRED")
            self.assertEqual(self.request("post","auth/otp/resend",dict(email=EMAIL,purpose="STAFF_ACTIVATION"),
                                         client=self.browser()).status_code,200)
            code = mail_code()
            self.assertEqual(self.activate(code).status_code,200)
            self.assertEqual(self.activate(code).json()["code"],"OTP_USED")
        user = User.objects.get(pk=record["id"])
        self.assertTrue(user.check_password(SECRET))
        self.assertEqual(self.request("post",f"{STAFF}/{record['id']}/resend-activation").status_code,409)
        self.assertTrue(AuditEntry.objects.filter(action="STAFF_ACTIVATED",actor=user).exists())
        self.assertTrue(AuditEntry.objects.filter(action="STAFF_ACTIVATION_RESENT",actor=None).exists())

    def test_invitation_after_unfinished_signup_isolated_by_purpose(self):
        with patch("accounts.otp.secrets.randbelow", return_value=123123):
            self.assertEqual(self.request("post","auth/register",dict(email=EMAIL, fullName="Người đăng ký",
                             password=SECRET,confirmPassword=SECRET)).status_code,200)
        old_code = mail_code()
        record = self.invite()
        self.assertEqual(record["emailDeliveryStatus"],"FAILED")
        self.assertEqual(self.activate(old_code).json()["code"],"OTP_INVALID")
        with patch("accounts.otp.timezone.now",return_value=timezone.now()+timedelta(seconds=61)), patch(
                "accounts.otp.secrets.randbelow",return_value=987987):
            self.assertEqual(self.request("post",f"{STAFF}/{record['id']}/resend-activation").status_code,200)
            self.assertEqual(self.activate(old_code).json()["code"],"OTP_INVALID")
            self.assertEqual(self.activate(mail_code()).status_code,200)
        self.assertEqual(User.objects.get(email=EMAIL).role,"STAFF")

    def test_lock_revokes_outstanding_password_reset_after_unlock(self):
        record = self.invite()
        self.assertEqual(self.activate(mail_code()).status_code,200)
        with patch("accounts.otp.timezone.now",return_value=timezone.now()+timedelta(seconds=61)), patch(
                "accounts.mail.queue_reset",side_effect=lambda ch, code, eligible: services.mail.deliver(ch,code)):
            self.assertEqual(self.request("post","auth/password-reset/request",{"email":EMAIL}).status_code,200)
        reset_code = mail_code()
        fresh = self.request("get",STAFF+"/"+record["id"]).json()
        locked = self.lock(fresh,"LOCK").json()
        self.assertEqual(self.lock(locked,"UNLOCK").json()["status"],"ACTIVE")
        attempted = self.request("post","auth/password-reset/confirm",dict(email=EMAIL,code=reset_code,
                                 newPassword="Modified123",confirmPassword="Modified123"))
        self.assertEqual(attempted.json()["code"],"OTP_USED")
        self.assertTrue(User.objects.get(email=EMAIL).check_password(SECRET))

    def test_lock_unlock_sessions_permissions_and_secrets(self):
        record = self.invite()
        code = mail_code()
        locked = self.lock(record,"LOCK").json()
        self.assertEqual(locked["status"],"LOCKED")
        self.assertNotEqual(self.activate(code).status_code,200)
        self.assertEqual(self.request("post",f"{STAFF}/{record['id']}/resend-activation").status_code,403)
        unlocked = self.lock(locked,"UNLOCK").json()
        self.assertEqual(unlocked["status"],"INVITED")
        self.assertNotEqual(self.activate(code).status_code,200)
        self.assertEqual(self.request("post",f"{STAFF}/{record['id']}/resend-activation").status_code,429)
        with patch("accounts.otp.timezone.now",return_value=timezone.now()+timedelta(seconds=61)):
            self.request("post",f"{STAFF}/{record['id']}/resend-activation")
            self.assertEqual(self.activate(mail_code()).status_code,200)
        url = STAFF + "/" + record["id"]
        client = self.browser()
        login = dict(email=EMAIL,password=SECRET,backoffice=True)
        session = self.request("post","auth/login",login,client).json()["user"]
        self.assertEqual((session["staffCode"], session["permissions"]),("NV_101",["STAFF_PAYMENT_VIEW"]))
        version = self.request("get",url).json()["updatedAt"]
        grant = dict(permissions=["STAFF_REVIEW"],reason="Phân công vận hành",expectedUpdatedAt=version)
        for extra in ({"reason":"a"*501},{"reason":"abc"},{"permissions":["ADMIN"]}):
            self.assertEqual(self.request("put",url+"/permissions",{**grant,**extra}).status_code,400)
        for reason in ("abc","x"*501):
            self.assertEqual(self.request("post",url+"/lock-state",dict(action="LOCK",reason=reason,expectedUpdatedAt=version)).status_code,400)
        grant["reason"] = f"Nhận việc password={SECRET} OTP: {code}"
        updated = self.request("put",url+"/permissions",grant).json()
        self.assertFalse(client.get(ROOT+"auth/session").json()["authenticated"])
        self.assertEqual(self.request("post","auth/login",login,client).json()["user"]["permissions"],["STAFF_REVIEW"])
        locked = self.lock(updated,"LOCK").json()
        self.assertEqual(self.request("post","auth/login",login,client).status_code,403)
        self.assertEqual(self.lock(locked,"UNLOCK").json()["status"],"ACTIVE")
        self.assertFalse(client.get(ROOT+"auth/session").json()["authenticated"])
        self.assertTrue(self.request("post","auth/login",login,client).json()["authenticated"])
        events = self.request("get","admin/audit-logs",{"target_id":record["id"]}).json()["items"]
        text = json.dumps(events)
        for secret in (SECRET,code,client.cookies["sessionid"].value):
            self.assertNotIn(secret,text)
        self.assertTrue({"STAFF_CREATED","STAFF_ACTIVATED","STAFF_ACTIVATION_RESENT","STAFF_LOCKED","STAFF_UNLOCKED",
                         "STAFF_PERMISSIONS_UPDATED"} <= {e["action"] for e in events})

    def test_module_permission_matrix_through_drf(self):
        class ModuleView(APIView):
            permission_classes = [IsAuthenticated, StaffModuleAccess]
            required_staff_permission = None
            def get(self, request):
                return Response(status=204)
            post = get
        factory = APIRequestFactory()
        worker = User.objects.create_user(EMAIL, SECRET, full_name="Worker",role="STAFF")
        for held in STAFF_PERMISSIONS:
            worker.permissions = [held]
            for needed in STAFF_PERMISSIONS:
                request = factory.get("/")
                force_authenticate(request, user=worker)
                self.assertEqual(ModuleView.as_view(required_staff_permission=needed)(request).status_code,
                                 204 if held == needed else 403)
        worker.permissions = ["STAFF_PAYMENT_VIEW"]
        request = factory.post("/")
        force_authenticate(request, user=worker)
        self.assertEqual(ModuleView.as_view(required_staff_permission="STAFF_PAYMENT_VIEW")(request).status_code,403)

    def test_failed_creation_delivery_and_shared_quota(self):
        with patch("accounts.mail.send_mail",side_effect=OSError):
            record = self.invite()
        self.assertEqual(record["emailDeliveryStatus"],"FAILED")
        self.assertIsNone(record["lastActivationSentAt"])
        self.assertFalse(OtpChallenge.objects.get().digest)
        url = f"{STAFF}/{record['id']}/resend-activation"
        t0 = OtpBucket.objects.get(pk=EMAIL).last_sent_at
        for i in range(1,5):
            with patch("accounts.otp.timezone.now",return_value=t0+timedelta(minutes=i)):
                if i == 1:
                    response = self.request("post","auth/password-reset/request",{"email":EMAIL})
                else:
                    response = self.request("post",url)
                self.assertEqual(response.status_code,200)
        with patch("accounts.otp.timezone.now",return_value=t0+timedelta(minutes=5)):
            denied = self.request("post",url)
            self.assertEqual(denied.status_code,429)
            self.assertEqual(denied.json()["meta"]["burstLockedUntil"],(t0+timedelta(minutes=9)).isoformat())
            self.assertEqual(self.activate(mail_code()).status_code,200)
        self.assertEqual(StaffRecord.objects.count(),1)

    @override_settings(EMAIL_BACKEND="django.core.mail.backends.smtp.EmailBackend",EMAIL_HOST_PASSWORD="")
    def test_missing_smtp_preserves_invite_without_charging_quota(self):
        record = self.invite()
        self.assertEqual((record["status"],record["emailDeliveryStatus"]),("INVITED","FAILED"))
        self.assertEqual(OtpBucket.objects.get(pk=EMAIL).sends,0)
        self.assertEqual(self.request("post",f"{STAFF}/{record['id']}/resend-activation").status_code,503)


@override_settings(EMAIL_BACKEND=MEMORY)
class StaffConcurrency(TransactionTestCase):
    def setUp(self):
        self.admin = User.objects.create_superuser("admin@example.test", SECRET, full_name="Admin")
        self.data = {**FORM,"email":EMAIL,"staffCode":"NV_101"}

    def race(self, callback):
        barrier = Barrier(2)
        def worker():
            try:
                barrier.wait(timeout=5)
                callback()
                return 200
            except Problem as e:
                return e.status_code
            finally:
                close_old_connections()
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(worker) for _ in range(2)]
            return sorted(f.result(timeout=20) for f in futures)

    def test_parallel_create_edit_and_activation(self):
        self.assertEqual(connection.vendor,"postgresql")
        self.assertEqual(self.race(lambda: services.invite(self.admin,self.data)),[200,409])
        self.assertEqual(len(mail.outbox),1)
        record = StaffRecord.objects.get()
        data = dict(reason="Phân công mới",permissions=["STAFF_REVIEW"],expectedUpdatedAt=record.user.updated_at)
        self.assertEqual(self.race(lambda: services.set_permissions(self.admin,record.pk,data)),[200,409])
        code = mail_code()
        self.assertEqual(self.race(lambda: services.activate(dict(email=EMAIL,password=SECRET,code=code))),[200,400])
        self.assertEqual(AuditEntry.objects.filter(action="STAFF_ACTIVATED").count(),1)

    def test_slow_smtp_does_not_block_lock_or_overwrite_it(self):
        entered, release = Event(), Event()
        def delayed(*args, **kwargs):
            self.assertFalse(connection.in_atomic_block)
            entered.set()
            if not release.wait(8):
                raise AssertionError("Lock was blocked by SMTP")
            return 1
        def create():
            try:
                return services.invite(self.admin,self.data)
            finally:
                close_old_connections()
        with ThreadPoolExecutor(max_workers=1) as pool, patch("accounts.mail.send_mail",side_effect=delayed):
            pending = pool.submit(create)
            try:
                self.assertTrue(entered.wait(5))
                record = StaffRecord.objects.get()
                services.set_lock(self.admin,record.pk,dict(action="LOCK",reason="Dừng lời mời",expectedUpdatedAt=record.user.updated_at))
            finally:
                release.set()
            record, state = pending.result(timeout=5)
        self.assertIsNone(state)
        self.assertEqual((record.user.status,record.delivery_status),("LOCKED","NOT_REQUIRED"))
