import re
from collections.abc import Mapping

from rest_framework import serializers


class InputSerializer(serializers.Serializer):
    def to_internal_value(self, data):
        if isinstance(data, Mapping):
            extra = set(data) - self.fields.keys()
            if extra:
                raise serializers.ValidationError({key: "Trường này không được phép." for key in extra})
        return super().to_internal_value(data)


class EmailInput(InputSerializer):
    email = serializers.EmailField(max_length=254)

    def validate_email(self, value):
        return value.lower()


def password_field():
    return serializers.CharField(trim_whitespace=False, max_length=1024, write_only=True)


class PasswordPair:
    password_key = "newPassword"

    def validate(self, attrs):
        password = attrs[self.password_key]
        if len(password) < 8 or not re.search("[a-zA-Z]", password) or not re.search("[0-9]", password):
            raise serializers.ValidationError({self.password_key: "Mật khẩu cần ít nhất 8 ký tự, gồm chữ và số."})
        if password != attrs["confirmPassword"]:
            raise serializers.ValidationError({"confirmPassword": "Mật khẩu xác nhận không khớp."})
        return attrs


class RegisterInput(PasswordPair, EmailInput):
    password_key = "password"
    fullName = serializers.CharField(min_length=2, max_length=150)
    password = password_field()
    confirmPassword = password_field()


class LoginInput(EmailInput):
    password = password_field()
    backoffice = serializers.BooleanField(default=False)


class VerifyInput(EmailInput):
    code = serializers.RegexField(r"\A[0-9]{6}\Z", trim_whitespace=False)


class ResetInput(PasswordPair, VerifyInput):
    newPassword = password_field()
    confirmPassword = password_field()


class ChangePasswordInput(PasswordPair, InputSerializer):
    currentPassword = password_field()
    newPassword = password_field()
    confirmPassword = password_field()


class OtpInput(EmailInput):
    purpose = serializers.ChoiceField(choices=("REGISTER", "PASSWORD_RESET", "STAFF_ACTIVATION"))


class ProfileInput(InputSerializer):
    fullName = serializers.CharField(source="full_name", min_length=2, max_length=150)
    displayName = serializers.CharField(source="display_name", min_length=2, max_length=80)
    phone = serializers.CharField(allow_blank=True, max_length=32)
    categoryIds = serializers.ListField(source="category_ids", child=serializers.CharField(max_length=64), max_length=100)
    defaultBudgetVnd = serializers.IntegerField(source="default_budget_vnd", allow_null=True, min_value=0, max_value=9007199254740991)
    defaultPartySize = serializers.IntegerField(source="default_party_size", min_value=1, max_value=50)
    pace = serializers.ChoiceField(choices=("SLOW", "MODERATE", "FAST"))

    def validate_categoryIds(self, values):
        return list(dict.fromkeys(values))


def profile_data(user):
    fields = ProfileInput(user).data
    staff_fields = {}
    if user.role == "STAFF":
        staff_fields["staffStatus"] = user.status
        record = getattr(user, "staff_record", None)
        if record:
            staff_fields["staffCode"] = record.code
    return {
        "id": str(user.pk), "email": user.email, "role": user.role,
        "fullName": fields["fullName"], "displayName": fields["displayName"],
        "phone": fields["phone"], "avatarUrl": None,
        "permissions": user.permissions if user.role == "STAFF" else [],
        **staff_fields,
        "preferences": {k: fields[k] for k in ("categoryIds", "defaultBudgetVnd", "defaultPartySize", "pace")},
        "updatedAt": user.updated_at.isoformat(),
    }
