import re
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier, Event
from unittest.mock import patch

from django.contrib.auth.hashers import check_password
from django.core import mail
from django.db import IntegrityError, close_old_connections, connection, transaction
from django.test import SimpleTestCase, TestCase, TransactionTestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from . import otp
from .errors import Problem
from .models import OtpBucket, OtpChallenge, User

ROOT = "/api/v1/"
EMAIL = "member@example.test"
PASSWORD = "MemberSecret21"
NEW = "ChangedSecret42"
REG = {"email": EMAIL.upper(), "fullName": "Thành Viên", "password": PASSWORD, "confirmPassword": PASSWORD}
MAIL = "django.core.mail.backends.locmem.EmailBackend"


def mail_code():
    return re.search(r"\b[0-9]{6}\b", mail.outbox[-1].body).group()


@override_settings(EMAIL_BACKEND=MAIL)
class OtpEmailTest(SimpleTestCase):
    def test_all_purposes_send_matching_html_and_plain_text(self):
        expires = timezone.now() + otp.TTL
        deadline = timezone.localtime(expires).strftime("%H:%M:%S · %d/%m/%Y")
        for purpose, title in [
            ("REGISTER", "Xác nhận email đăng ký"),
            ("PASSWORD_RESET", "Đặt lại mật khẩu"),
            ("STAFF_ACTIVATION", "Kích hoạt tài khoản nhân viên"),
        ]:
            with self.subTest(purpose=purpose):
                challenge = OtpChallenge(bucket_id=EMAIL, purpose=purpose, expires_at=expires)
                self.assertTrue(otp.mail.deliver(challenge, "012345"))
                message = mail.outbox[-1]
                self.assertEqual(message.to, [EMAIL])
                self.assertTrue(message.from_email.startswith("TripLoom <"))
                self.assertIn(title, message.subject)
                self.assertNotIn("012345", message.subject)
                self.assertEqual([part.mimetype for part in message.alternatives], ["text/html"])
                for body in [message.body, message.alternatives[0].content]:
                    self.assertIn(title, body)
                    self.assertEqual(body.count("012345"), 1)
                    self.assertIn(deadline, body)
                    self.assertIn("2 phút", body)


@override_settings(EMAIL_BACKEND=MAIL)
class AccountAPI(TestCase):
    def setUp(self):
        self.client = APIClient(enforce_csrf_checks=True)
        self.client.get(ROOT + "auth/session")

    def send(self, path, data=None, method="post", client=None):
        client = client or self.client
        return getattr(client, method)(ROOT + path, data or {}, format="json",
                                       HTTP_X_CSRFTOKEN=client.cookies["csrftoken"].value,
                                       HTTP_ORIGIN="http://localhost:5173")

    def login(self, **extra):
        return self.send("auth/login", {"email": EMAIL, "password": PASSWORD, **extra})

    def member(self):
        return User.objects.create_user(EMAIL, PASSWORD, full_name="Thành Viên")

    def register(self):
        self.assertEqual(self.send("auth/register", REG).status_code, 200)
        code = mail_code()
        self.assertFalse(User.objects.exists())
        self.assertTrue(check_password(PASSWORD, OtpChallenge.objects.get().pending_password))
        self.assertNotEqual(OtpChallenge.objects.get().digest, code)
        self.assertEqual(self.send("auth/register/verify", {"email": EMAIL, "code": code}).status_code, 201)
        return code

    def test_registration_and_replay(self):
        code = self.register()
        user = User.objects.get()
        self.assertEqual((user.email, user.role, user.permissions), (EMAIL, "MEMBER", []))
        self.assertTrue(user.check_password(PASSWORD))
        self.assertFalse(self.client.get(ROOT + "auth/session").json()["authenticated"])
        self.assertEqual(self.send("auth/register/verify", {"email": EMAIL, "code": code}).json()["code"], "OTP_USED")
        self.assertEqual(self.send("auth/register", REG).status_code, 409)

    def test_competing_registration_cannot_substitute_another_password(self):
        self.send("auth/register", REG)
        second = APIClient(enforce_csrf_checks=True)
        second.get(ROOT + "auth/session")
        with patch("accounts.otp.timezone.now", return_value=timezone.now() + timedelta(seconds=61)):
            replaced = self.send("auth/register", {**REG, "password": NEW, "confirmPassword": NEW}, client=second)
            self.assertEqual(replaced.status_code, 200)
            verify = {"email": EMAIL, "code": mail_code()}
            self.assertEqual(self.send("auth/register/verify", verify).status_code, 409)
            self.assertFalse(User.objects.exists())
            self.assertEqual(self.send("auth/register/verify", verify, client=second).status_code, 201)
            self.assertTrue(User.objects.get().check_password(NEW))

    def test_validation_and_owner(self):
        for data in ({**REG, "role": "ADMIN"}, {**REG, "email": "bad"}, {**REG, "confirmPassword": "wrong"},
                     {**REG, "password": "12345678", "confirmPassword": "12345678"}):
            self.assertEqual(self.send("auth/register", data).status_code, 400)
        self.assertFalse(OtpBucket.objects.exists())
        owner = self.member()
        other = User.objects.create_user("other@example.test", PASSWORD, full_name="Người Khác")
        self.assertEqual(self.client.get(ROOT + "profile").status_code, 401)
        self.assertEqual(self.login().status_code, 200)
        from catalog.models import Category
        Category.objects.create(id="A", name="Di sản", slug="di-san", description="Di sản văn hóa")
        fields = dict(fullName="Tên mới", displayName="Tên", phone="0905000000", categoryIds=["A", "A"],
                      defaultBudgetVnd=1200000, defaultPartySize=3, pace="FAST")
        for invalid in ({"id": str(other.pk)}, {"permissions": ["STAFF_SERVICE"]}, {"email": other.email},
                        {"categoryIds": ["missing"]}, {"defaultPartySize": 51}, {"defaultBudgetVnd": -1}, {"pace": "WRONG"}):
            self.assertEqual(self.send("profile", {**fields, **invalid}, "put").status_code, 400)
        saved = self.send("profile", fields, "put").json()
        self.assertEqual(saved["preferences"]["categoryIds"], ["A"])
        self.assertEqual(saved, self.client.get(ROOT + "profile").json())
        owner.refresh_from_db()
        other.refresh_from_db()
        self.assertEqual((owner.full_name, other.full_name), ("Tên mới", "Người Khác"))
        with self.assertRaises(IntegrityError), transaction.atomic():
            User.objects.filter(pk=owner.pk).update(default_party_size=51)

    def test_csrf_session_cors_and_access(self):
        self.member()
        before = self.client.cookies["csrftoken"].value
        self.assertEqual(self.client.post(ROOT + "auth/login", REG, format="json").status_code, 403)
        self.assertEqual(self.client.post(ROOT + "auth/register", REG, format="json", HTTP_X_CSRFTOKEN=before,
                                          HTTP_ORIGIN="http://example.test").status_code, 403)
        allowed = self.client.get(ROOT + "auth/session", HTTP_ORIGIN="http://localhost:5173")
        self.assertEqual(allowed["Access-Control-Allow-Credentials"], "true")
        self.assertEqual(allowed["Access-Control-Allow-Origin"], "http://localhost:5173")
        denied = self.login(backoffice=True)
        self.assertEqual(denied.status_code, 403)
        self.assertFalse(self.client.get(ROOT + "auth/session").json()["authenticated"])
        self.assertEqual(self.login(password="invalid").status_code, 401)
        self.assertEqual(self.login().json()["user"]["email"], EMAIL)
        self.assertNotEqual(before, self.client.cookies["csrftoken"].value)
        self.assertTrue(self.client.cookies["sessionid"]["httponly"])
        self.assertEqual(self.client.post(ROOT + "auth/logout").status_code, 403)
        self.assertEqual(self.send("auth/logout").status_code, 204)
        self.assertEqual(self.client.get(ROOT + "profile").status_code, 401)

    def test_role_lock_and_permissions_revoke_sessions_even_after_reversal(self):
        user = self.member()
        for field, first, last in (("role", "STAFF", "MEMBER"), ("status", "LOCKED", "ACTIVE"),
                                   ("permissions", ["STAFF_SERVICE"], [])):
            self.assertEqual(self.login().status_code, 200)
            users = User.objects.filter(pk=user.pk)
            users.update(**{field: first})
            if first == "LOCKED":
                self.assertEqual(self.login().json()["code"], "ACCOUNT_LOCKED")
            users.update(**{field: last})
            self.assertFalse(self.client.get(ROOT + "auth/session").json()["authenticated"])
        User.objects.filter(pk=user.pk).update(role="ADMIN")
        self.assertEqual(self.login(backoffice=True).json()["user"]["role"], "ADMIN")

    def test_password_change_retains_only_current_session(self):
        self.member()
        self.login()
        other = APIClient()
        other.cookies.update(self.client.cookies.copy())
        data = dict(currentPassword="wrong", newPassword=NEW, confirmPassword=NEW)
        self.assertEqual(self.send("auth/change-password", data).status_code, 400)
        self.assertEqual(self.send("auth/change-password", {**data, "currentPassword": PASSWORD}).status_code, 200)
        self.assertEqual(self.client.get(ROOT + "profile").status_code, 200)
        self.assertEqual(other.get(ROOT + "profile").status_code, 401)
        self.assertEqual(self.login().status_code, 401)
        self.assertEqual(self.login(password=NEW).status_code, 200)

    def test_limits_refresh_purpose_and_fifth_code(self):
        start = timezone.now()
        email = {"email": EMAIL}
        with patch("accounts.otp.timezone.now", return_value=start):
            first = self.send("auth/register", REG).json()
            self.assertEqual(self.send("auth/password-reset/request", email).status_code, 429)
            self.assertEqual(first, self.client.get(ROOT+"auth/otp/state", {**email, "purpose": "REGISTER"}).json())
        with patch("accounts.otp.timezone.now", return_value=start+timedelta(seconds=60)):
            self.assertEqual(self.send("auth/password-reset/request", email).status_code, 200)
            self.assertEqual(OtpChallenge.objects.count(), 2)
        for i in range(2, 5):
            with patch("accounts.otp.timezone.now", return_value=start+timedelta(minutes=i)):
                current = self.send("auth/otp/resend", {**email, "purpose": "REGISTER"}).json()
                self.assertEqual(current["sendsUsedInBurst"], i+1)
        self.assertEqual(current["burstLockedUntil"], (start+timedelta(minutes=9)).isoformat())
        self.assertEqual(current["expiresAt"], (start+timedelta(minutes=6)).isoformat())
        with patch("accounts.otp.timezone.now", return_value=start+timedelta(minutes=5, seconds=59)):
            limited = self.send("auth/password-reset/request", email)
            self.assertEqual(limited.json()["meta"]["burstLockedUntil"], current["burstLockedUntil"])
            self.assertEqual(self.send("auth/register/verify", {**email, "code": mail_code()}).status_code, 201)
        with patch("accounts.otp.timezone.now", return_value=start+timedelta(minutes=9)):
            self.assertEqual(self.client.get(ROOT+"auth/otp/state", {**email, "purpose":"REGISTER"}).json()["sendsUsedInBurst"], 0)

    def test_attempts_replacement_expiry_and_purpose_binding(self):
        start = timezone.now()
        with patch("accounts.otp.timezone.now", return_value=start):
            self.send("auth/register", REG)
            code = mail_code()
            guessed = "111111" if code == "000000" else "000000"
            for remaining in (4, 3, 2, 1, 0):
                r = self.send("auth/register/verify", {"email": EMAIL, "code": guessed})
                self.assertEqual(r.json()["meta"]["remainingAttempts"], remaining)
            self.assertEqual(self.send("auth/register/verify", {"email":EMAIL,"code":code}).json()["code"], "OTP_MAX_ATTEMPTS")
        with patch("accounts.otp.timezone.now", return_value=start+timedelta(minutes=1)), patch("accounts.otp.secrets.randbelow", return_value=int(guessed)):
            self.send("auth/otp/resend", {"email":EMAIL, "purpose":"REGISTER"})
            self.assertEqual(self.send("auth/register/verify", {"email": EMAIL, "code": code}).json()["code"], "OTP_INVALID")
            self.assertEqual(self.send("auth/password-reset/confirm", {"email":EMAIL, "code":guessed, "newPassword":NEW, "confirmPassword":NEW}).status_code, 400)
        with patch("accounts.otp.timezone.now", return_value=start+timedelta(minutes=3)):
            self.assertEqual(self.send("auth/register/verify", {"email":EMAIL,"code":guessed}).json()["code"], "OTP_EXPIRED")

    @override_settings(EMAIL_BACKEND="django.core.mail.backends.smtp.EmailBackend", EMAIL_HOST_PASSWORD="")
    def test_missing_gmail_configuration_before_reservation(self):
        self.member()
        for email in (EMAIL, "missing@example.test"):
            result = self.send("auth/password-reset/request", {"email": email})
            self.assertEqual(result.status_code, 503)
            self.assertEqual(result.json()["code"], "EMAIL_DELIVERY_FAILED")
        self.assertFalse(OtpBucket.objects.exists())

    def test_smtp_failure_and_retry(self):
        start = timezone.now()
        with patch("accounts.otp.timezone.now", return_value=start), patch("accounts.mail.send_mail", side_effect=OSError):
            self.assertEqual(self.send("auth/register", REG).json()["code"], "EMAIL_DELIVERY_FAILED")
            self.assertTrue(OtpChallenge.objects.get().delivery_failed)
            self.assertFalse(OtpChallenge.objects.get().digest)
            self.assertEqual(self.send("auth/register", REG).status_code, 429)
            self.assertFalse(User.objects.exists())
        with patch("accounts.otp.timezone.now", return_value=start + timedelta(seconds=60)):
            self.assertEqual(self.send("auth/otp/resend", {"email":EMAIL, "purpose":"REGISTER"}).status_code, 200)
            self.assertEqual(self.send("auth/register/verify", {"email":EMAIL,"code":mail_code()}).status_code, 201)

    def test_reset_generic_and_no_unlock(self):
        user = self.member()
        self.login()
        now = timezone.now()
        def dispatch(challenge, code, eligible):
            if eligible:
                otp.mail.deliver(challenge, code)
        with patch("accounts.mail.queue_reset", side_effect=dispatch), patch("accounts.otp.timezone.now", return_value=now):
            missing = self.send("auth/password-reset/request", {"email":"absent@example.test"}).json()
            existing = self.send("auth/password-reset/request", {"email":EMAIL}).json()
            for key in set(existing) - {"email", "maskedEmail"}:
                self.assertEqual(existing[key], missing[key])
            self.assertEqual(len(mail.outbox), 1)
            data = {"email": EMAIL, "code":mail_code(), "newPassword":NEW, "confirmPassword":NEW}
            self.assertEqual(self.send("auth/password-reset/confirm", data).status_code, 200)
            self.assertFalse(self.client.get(ROOT+"auth/session").json()["authenticated"])
            self.assertEqual(self.send("auth/password-reset/confirm", data).json()["code"], "OTP_USED")
            self.assertEqual(self.login(password=NEW).status_code, 200)
        with patch("accounts.mail.queue_reset", side_effect=dispatch), patch("accounts.otp.timezone.now", return_value=now+timedelta(minutes=1)):
            self.send("auth/password-reset/request", {"email":EMAIL})
            User.objects.filter(pk=user.pk).update(status="LOCKED")
            self.assertEqual(self.send("auth/password-reset/confirm", {**data,"code":mail_code()}).status_code, 400)
            user.refresh_from_db()
            self.assertFalse(user.is_active)


@override_settings(EMAIL_BACKEND=MAIL)
class ConcurrentOTP(TransactionTestCase):
    def race(self, fn):
        barrier = Barrier(2)
        def worker():
            try:
                barrier.wait(timeout=5)
                fn()
                return 200
            except Problem as error:
                return error.status_code
            finally:
                close_old_connections()
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(worker) for _ in range(2)]
            return sorted(f.result(timeout=15) for f in futures)

    def test_two_senders_and_consumers(self):
        self.assertEqual(connection.vendor, "postgresql")
        self.assertEqual(self.race(lambda: otp.issue(EMAIL, "REGISTER", REG)), [200, 429])
        self.assertEqual(len(mail.outbox), 1)
        code = mail_code()
        self.assertEqual(self.race(lambda: otp.consume(EMAIL, "REGISTER", code)), [200, 400])
        self.assertEqual(User.objects.filter(email=EMAIL).count(), 1)

    def test_reset_worker_and_smtp_outside_transaction(self):
        User.objects.create_user(EMAIL, PASSWORD, full_name="Thành Viên")
        finished = Event()
        results = []
        deliver = otp.mail.deliver
        def observed(challenge, code):
            try:
                results.append(connection.in_atomic_block)
                return deliver(challenge, code)
            finally:
                finished.set()
        with patch("accounts.mail.deliver", side_effect=observed):
            otp.issue(EMAIL, "PASSWORD_RESET")
            self.assertTrue(finished.wait(5))
        self.assertEqual(results, [False])
        otp.consume(EMAIL, "PASSWORD_RESET", mail_code(), NEW)
        self.assertTrue(User.objects.get(email=EMAIL).check_password(NEW))
