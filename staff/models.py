import uuid

from django.conf import settings
from django.db import models
from django.db.models import Q


class StaffRecord(models.Model):
    user = models.OneToOneField(settings.AUTH_USER_MODEL, primary_key=True, on_delete=models.PROTECT, related_name="staff_record")
    code = models.CharField(max_length=30, unique=True)
    notes = models.CharField(max_length=1000, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="staff_invitations")
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    activated_at = models.DateTimeField(null=True)
    delivery_status = models.CharField(max_length=12, default="NOT_REQUIRED")
    delivery_message = models.CharField(max_length=250, default="Chưa xác nhận gửi thư kích hoạt.")
    last_sent_at = models.DateTimeField(null=True)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=Q(code__regex=r"^[A-Z0-9_-]{3,30}$"), name="staff_code_format"),
            models.CheckConstraint(condition=Q(delivery_status__in=["SENT", "FAILED", "NOT_REQUIRED"]), name="staff_delivery_status"),
        ]


class AuditEntry(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    timestamp = models.DateTimeField(auto_now_add=True, db_index=True)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.PROTECT)
    actor_name = models.CharField(max_length=150)
    target_type = models.CharField(max_length=24)
    target_id = models.CharField(max_length=64)
    target_label = models.CharField(max_length=200)
    action = models.CharField(max_length=40)
    action_label = models.CharField(max_length=100)
    reason = models.CharField(max_length=500, blank=True)
    before = models.JSONField(default=dict)
    after = models.JSONField(default=dict)

    class Meta:
        indexes = [models.Index(fields=["target_type", "target_id", "-timestamp"], name="audit_target_time")]
