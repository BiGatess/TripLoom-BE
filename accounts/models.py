import uuid

from django.contrib.auth.base_user import AbstractBaseUser, BaseUserManager
from django.contrib.postgres.fields import ArrayField
from django.db import models
from django.db.models import Q
from django.db.models.functions import Lower
from django.utils.crypto import salted_hmac


STAFF_PERMISSIONS = ("STAFF_DESTINATION", "STAFF_SERVICE", "STAFF_BOOKING", "STAFF_REVIEW", "STAFF_PAYMENT_VIEW")


class UserManager(BaseUserManager):
    def create_user(self, email, password=None, **fields):
        user = self.model(email=email.strip().lower(), **fields)
        user.display_name = user.display_name or user.full_name[:80]
        user.set_password(password)
        user.save(using=self._db)
        return user

    def create_superuser(self, email, password, **fields):
        return self.create_user(email, password, role="ADMIN", **fields)

    def get_by_natural_key(self, username):
        return self.get(email=username.strip().lower())


class User(AbstractBaseUser):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    email = models.EmailField(unique=True)
    full_name = models.CharField(max_length=150)
    display_name = models.CharField(max_length=80)
    phone = models.CharField(max_length=32, blank=True)
    role = models.CharField(max_length=8, default="MEMBER")
    status = models.CharField(max_length=8, default="ACTIVE")
    permissions = ArrayField(models.CharField(max_length=32), default=list, blank=True)
    auth_version = models.PositiveBigIntegerField(default=1)
    category_ids = ArrayField(models.CharField(max_length=64), default=list, blank=True)
    default_budget_vnd = models.PositiveBigIntegerField(null=True, blank=True)
    default_party_size = models.PositiveSmallIntegerField(default=2)
    pace = models.CharField(max_length=8, default="MODERATE")
    updated_at = models.DateTimeField(auto_now=True)
    objects = UserManager()
    USERNAME_FIELD = "email"
    REQUIRED_FIELDS = ["full_name"]

    @property
    def is_active(self):
        return self.status == "ACTIVE"

    def _get_session_auth_hash(self, secret=None):
        return salted_hmac(
            "triploom.session", f"{self.password}:{self.auth_version}",
            secret=secret, algorithm="sha256",
        ).hexdigest()

    class Meta:
        constraints = [
            models.CheckConstraint(condition=Q(email=Lower("email")), name="user_email_normalized"),
            models.CheckConstraint(condition=Q(role__in=["MEMBER", "ADMIN", "STAFF"]), name="user_role"),
            models.CheckConstraint(condition=Q(permissions__contained_by=list(STAFF_PERMISSIONS)), name="user_known_permissions"),
            models.CheckConstraint(condition=Q(status__in=["ACTIVE", "LOCKED"]) | Q(role="STAFF", status="INVITED"), name="user_status"),
            models.CheckConstraint(condition=Q(default_party_size__range=(1, 50)), name="profile_party"),
            models.CheckConstraint(condition=Q(default_budget_vnd__lte=9007199254740991), name="profile_budget_js"),
            models.CheckConstraint(condition=Q(pace__in=["SLOW", "MODERATE", "FAST"]), name="profile_pace"),
        ]


class OtpBucket(models.Model):
    email = models.EmailField(primary_key=True)
    sends = models.PositiveSmallIntegerField(default=0)
    last_sent_at = models.DateTimeField(null=True)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=Q(sends__lte=5), name="otp_burst_limit"),
            models.CheckConstraint(condition=Q(email=Lower("email")), name="otp_email_normalized"),
        ]


class OtpChallenge(models.Model):
    bucket = models.ForeignKey(OtpBucket, on_delete=models.CASCADE)
    purpose = models.CharField(max_length=20)
    nonce = models.UUIDField(default=uuid.uuid4)
    digest = models.CharField(max_length=64, blank=True)
    expires_at = models.DateTimeField()
    failures = models.PositiveSmallIntegerField(default=0)
    used = models.BooleanField(default=False)
    delivery_failed = models.BooleanField(default=False)
    pending_name = models.CharField(max_length=150, blank=True)
    pending_password = models.CharField(max_length=128, blank=True)
    # Bind resets to account credentials and replacement signups to their browser.
    credential_tag = models.CharField(max_length=64, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["bucket", "purpose"], name="otp_email_purpose"),
            models.CheckConstraint(condition=Q(failures__lte=5), name="otp_attempt_limit"),
            models.CheckConstraint(condition=Q(purpose__in=["REGISTER", "PASSWORD_RESET", "STAFF_ACTIVATION"]), name="otp_purpose"),
        ]
