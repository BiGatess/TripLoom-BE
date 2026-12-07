from contextlib import contextmanager
import secrets
import uuid
from datetime import timedelta
from hmac import compare_digest

from django.contrib.auth.hashers import make_password
from django.db import IntegrityError, transaction
from django.utils import timezone
from django.utils.crypto import salted_hmac

from . import mail
from .errors import Problem
from .models import OtpBucket, OtpChallenge, User

TTL = timedelta(minutes=2)
COOLDOWN = timedelta(seconds=60)
LOCKOUT = timedelta(minutes=5)
RESET_MESSAGE = "Nếu email đủ điều kiện, mã xác thực sẽ được gửi đến hộp thư của bạn."


def digest(nonce, code):
    return salted_hmac("triploom.otp", f"{nonce}:{code}", algorithm="sha256").hexdigest()


def deadlines(bucket, now):
    if not bucket or not bucket.last_sent_at:
        return 0, None, None
    locked = bucket.last_sent_at + LOCKOUT if bucket.sends == 5 else None
    if locked and now >= locked:
        return 0, None, None
    return bucket.sends, locked or bucket.last_sent_at + COOLDOWN, locked


def state(email, purpose, bucket, challenge, now):
    sends, resend, locked = deadlines(bucket, now)
    local, domain = email.rsplit("@", 1)
    failed = bool(challenge and challenge.delivery_failed and purpose != "PASSWORD_RESET")
    valid = challenge and not challenge.used and challenge.failures < 5 and not failed
    return {
        "email": email, "maskedEmail": f"{local[0]}***@{domain}", "purpose": purpose,
        "expiresAt": challenge.expires_at.isoformat() if valid else None,
        "resendAvailableAt": resend.isoformat() if resend else None,
        "burstLockedUntil": locked.isoformat() if locked else None,
        "sendsUsedInBurst": sends, "maxSendsPerBurst": 5,
        "remainingAttempts": 5 - challenge.failures if challenge else 5,
        "message": RESET_MESSAGE if purpose == "PASSWORD_RESET" else "Nhập mã xác thực từ email.",
        **({"emailDeliveryFailed": True} if failed else {}),
    }


def read_state(email, purpose):
    with transaction.atomic():
        bucket = OtpBucket.objects.select_for_update().filter(pk=email).first()
        challenge = OtpChallenge.objects.filter(bucket=bucket, purpose=purpose).first() if bucket else None
        return state(email, purpose, bucket, challenge, timezone.now())


def conflict():
    return Problem(409, "CONFLICT", "Email đã được đăng ký.", {"email": "Email đã tồn tại."})


def lock_bucket(email):
    bucket, _ = OtpBucket.objects.select_for_update().get_or_create(email=email)
    return bucket


def reserve_locked(bucket, purpose, registration=None, registration_key=None, encoded=None):
    """Caller owns the bucket row lock and, for activation, an eligible invitation."""
    email = bucket.email
    now = timezone.now()
    challenge = OtpChallenge.objects.filter(bucket=bucket, purpose=purpose).first()
    user = User.objects.filter(email=email).first()
    if purpose == "REGISTER":
        if user:
            raise conflict()
        if not registration and not (challenge and challenge.pending_password):
            raise Problem(409, "CONFLICT", "Vui lòng điền thông tin đăng ký trước.")
    sends, resend, locked = deadlines(bucket, now)
    if resend and now < resend:
        raise Problem(429, "RATE_LIMITED", "Chưa tới thời điểm gửi lại mã.",
                      meta={"resendAvailableAt": resend.isoformat(), "burstLockedUntil": locked.isoformat() if locked else None})
    mail.check_mail_config()
    if challenge is None:
        challenge = OtpChallenge(bucket=bucket, purpose=purpose)
    if registration:
        # If another form replaces an unfinished signup, its password may
        # only be confirmed by the browser that submitted the replacement.
        if challenge.pending_password:
            if not registration_key:
                raise Problem(403, "FORBIDDEN", "Vui lòng tải lại trang đăng ký để làm mới CSRF.")
            challenge.credential_tag = digest("registration", registration_key)
        challenge.pending_name = registration["fullName"]
        challenge.pending_password = encoded
    eligible = bool(user and user.is_active)
    code = f"{secrets.randbelow(1000000):06d}"
    if challenge.digest and compare_digest(challenge.digest, digest(challenge.nonce, code)):
        code = f"{(int(code) + 1 + secrets.randbelow(999999)) % 1000000:06d}"
    challenge.nonce = uuid.uuid4()
    challenge.digest = digest(challenge.nonce, code)
    if purpose == "PASSWORD_RESET":
        challenge.credential_tag = user.get_session_auth_hash() if eligible else ""
    challenge.expires_at = now + TTL
    challenge.used = challenge.delivery_failed = False
    challenge.failures = 0
    challenge.save()
    bucket.sends = sends + 1
    bucket.last_sent_at = now
    bucket.save(update_fields=["sends", "last_sent_at"])
    result = state(email, purpose, bucket, challenge, now)
    return challenge, code, result


def issue(email, purpose, registration=None, registration_key=None):
    if purpose not in {"REGISTER", "PASSWORD_RESET"}:
        raise ValueError("Activation requires an invitation")
    encoded = make_password(registration["password"]) if registration else None
    with transaction.atomic():
        bucket = lock_bucket(email)
        challenge, code, result = reserve_locked(bucket, purpose, registration, registration_key, encoded)
        eligible = bool(challenge.credential_tag)
    if purpose == "PASSWORD_RESET":
        mail.queue_reset(challenge, code, eligible)
    elif not mail.deliver(challenge, code):
        raise mail.unavailable({key: result[key] for key in ("resendAvailableAt", "burstLockedUntil")})
    return result


def verify_error(challenge, code, now):
    if not challenge:
        return Problem(400, "OTP_INVALID", "Mã xác thực không hợp lệ.")
    if challenge.used:
        return Problem(400, "OTP_USED", "Mã xác thực đã được sử dụng.")
    if now >= challenge.expires_at:
        return Problem(410, "OTP_EXPIRED", "Mã xác thực đã hết hạn.")
    if challenge.failures >= 5:
        return Problem(400, "OTP_MAX_ATTEMPTS", "Mã bị vô hiệu sau 5 lần nhập sai.")
    if not compare_digest(challenge.digest, digest(challenge.nonce, code)):
        challenge.failures += 1
        challenge.save(update_fields=["failures"])
        remaining = 5 - challenge.failures
        return Problem(400, "OTP_INVALID" if remaining else "OTP_MAX_ATTEMPTS",
                       "Mã chưa đúng." if remaining else "Mã đã bị vô hiệu.", meta={"remainingAttempts": remaining})
    return None


@contextmanager
def verified_challenge(email, purpose, code):
    with transaction.atomic():
        bucket = OtpBucket.objects.select_for_update().filter(pk=email).first()
        challenge = OtpChallenge.objects.filter(bucket=bucket, purpose=purpose).first()
        error = verify_error(challenge, code, timezone.now())
        if not error:
            yield challenge
            challenge.used = True
            challenge.digest = challenge.pending_password = challenge.pending_name = challenge.credential_tag = ""
            challenge.save()
    # Commit a wrong guess before DRF translates it to an error response.
    if error:
        raise error


def consume(email, purpose, code, new_password=None, registration_key=None):
    with verified_challenge(email, purpose, code) as challenge:
        if purpose == "REGISTER":
            if challenge.credential_tag and not compare_digest(challenge.credential_tag, digest("registration", registration_key or "")):
                raise Problem(409, "CONFLICT", "Thông tin đăng ký đã được nhập lại. Hãy xác thực trong trình duyệt vừa gửi biểu mẫu đăng ký.")
            try:
                with transaction.atomic():
                    name = challenge.pending_name
                    short_name = " ".join(name.split()[-2:])
                    User.objects.create(email=email, full_name=name, display_name=short_name[:80],
                                        password=challenge.pending_password)
            except IntegrityError:
                if User.objects.filter(email=email).exists():
                    raise conflict()
                raise
        else:
            user = User.objects.select_for_update().filter(email=email).first()
            if not user or not user.is_active or not compare_digest(user.get_session_auth_hash(), challenge.credential_tag):
                raise Problem(400, "OTP_INVALID", "Mã xác thực không hợp lệ.")
            user.set_password(new_password)
            user.save(update_fields=["password", "updated_at"])
