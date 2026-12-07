from django.utils import timezone
from rest_framework import serializers

from accounts.access import STAFF_PERMISSIONS
from accounts.serializers import EmailInput, InputSerializer, PasswordPair, VerifyInput, password_field


def permissions_field():
    return serializers.ListField(child=serializers.ChoiceField(choices=STAFF_PERMISSIONS), allow_empty=True)


class StaffFields(InputSerializer):
    fullName = serializers.CharField(min_length=2, max_length=150)
    phone = serializers.CharField(max_length=20, allow_blank=True)
    notes = serializers.CharField(max_length=1000, allow_blank=True)


class CreateStaff(StaffFields, EmailInput):
    staffCode = serializers.RegexField(r"\A[A-Za-z0-9_-]{3,30}\Z")
    permissions = permissions_field()

    def validate_staffCode(self, value):
        return value.upper()


class Versioned(InputSerializer):
    expectedUpdatedAt = serializers.DateTimeField()


class UpdateStaff(StaffFields, Versioned):
    pass


class SecurityChange(Versioned):
    reason = serializers.CharField(min_length=5, max_length=500)


class PermissionsChange(SecurityChange):
    permissions = permissions_field()


class LockChange(SecurityChange):
    action = serializers.ChoiceField(choices=("LOCK", "UNLOCK"))


class Activation(PasswordPair, VerifyInput):
    password_key = "password"
    password = password_field()
    confirmPassword = password_field()


class PageQuery(InputSerializer):
    page = serializers.IntegerField(min_value=1, default=1)
    page_size = serializers.IntegerField(min_value=1, max_value=100, default=10)
    query = serializers.CharField(max_length=250, allow_blank=True, default="")


class StaffQuery(PageQuery):
    status = serializers.ChoiceField(choices=("INVITED", "ACTIVE", "LOCKED", "ALL"), default="ALL")
    permission = serializers.ChoiceField(choices=(*STAFF_PERMISSIONS, "ALL"), default="ALL")


class AuditQuery(PageQuery):
    page_size = serializers.IntegerField(min_value=1, max_value=100, default=12)
    target_type = serializers.ChoiceField(choices=("STAFF", "BOOKING", "PAYMENT_EVENT", "REVIEW", "CATALOG", "ALL"), default="ALL")
    target_id = serializers.CharField(max_length=200, required=False)
    from_date = serializers.DateField(required=False)
    to_date = serializers.DateField(required=False)

    def validate(self, attrs):
        if "from_date" in attrs and "to_date" in attrs and attrs["from_date"] > attrs["to_date"]:
            raise serializers.ValidationError({"to_date": "Ngày kết thúc phải từ ngày bắt đầu trở đi."})
        return attrs


def timestamp(value):
    return timezone.localtime(value).isoformat() if value else None


def staff_data(record):
    user = record.user
    return {
        "id": str(user.pk), "staffCode": record.code, "fullName": user.full_name,
        "email": user.email, "phone": user.phone, "notes": record.notes, "status": user.status,
        "hasActivatedBefore": record.activated_at is not None, "permissions": user.permissions,
        "emailDeliveryStatus": record.delivery_status, "emailDeliveryMessage": record.delivery_message,
        "lastActivationSentAt": timestamp(record.last_sent_at), "createdBy": record.created_by.full_name,
        "createdAt": timestamp(record.created_at), "lastLoginAt": timestamp(user.last_login),
        "updatedAt": timestamp(user.updated_at), "authVersion": user.auth_version,
    }


def audit_data(entry):
    return {
        "id": str(entry.pk), "timestamp": timestamp(entry.timestamp),
        "actorId": str(entry.actor_id) if entry.actor_id else "", "actorName": entry.actor_name,
        "targetType": entry.target_type, "targetId": entry.target_id, "targetLabel": entry.target_label,
        "action": entry.action, "actionLabel": entry.action_label, "reason": entry.reason,
        "beforeSummary": entry.before, "afterSummary": entry.after,
    }
