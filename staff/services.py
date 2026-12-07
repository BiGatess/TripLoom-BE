from datetime import timedelta

from django.contrib.auth.hashers import make_password
from django.db import IntegrityError, transaction
from django.utils import timezone

from accounts import mail, otp
from accounts.errors import Problem
from accounts.models import OtpChallenge, User
from .audit import record_event
from .models import StaffRecord
from .queries import get_record, records

ACTIVATION = "STAFF_ACTIVATION"
LABELS = {
    "STAFF_CREATED": "Tạo lời mời nhân viên",
    "STAFF_UPDATED": "Cập nhật hồ sơ nhân viên",
    "STAFF_PERMISSIONS_UPDATED": "Thay đổi nhóm quyền nhân viên",
    "STAFF_LOCKED": "Khóa tài khoản nhân viên",
    "STAFF_UNLOCKED": "Mở khóa tài khoản nhân viên",
    "STAFF_ACTIVATION_SENT": "Gửi thư kích hoạt nhân viên",
    "STAFF_ACTIVATION_RESENT": "Gửi lại thư kích hoạt nhân viên",
    "STAFF_ACTIVATION_FAILED": "Gửi thư kích hoạt thất bại",
    "STAFF_ACTIVATED": "Nhân viên kích hoạt tài khoản",
}


def audit(record, actor, action, reason="", before=None, after=None):
    record_event(actor, "STAFF", record.pk, f"{record.code} · {record.user.full_name}", action, LABELS[action],
                 reason, before, after)


def require_admin(actor):
    if not (actor.is_authenticated and actor.is_active and actor.role == "ADMIN"):
        raise Problem(403, "FORBIDDEN", "Chỉ quản trị viên được quản lý nhân viên.")


def update_user(record, **fields):
    # Strictly advance the FE version, including edits of staff-only fields.
    user = record.user
    stamp = max(timezone.now(), user.updated_at + timedelta(microseconds=1))
    User.objects.filter(pk=user.pk).update(updated_at=stamp, **fields)
    user.refresh_from_db()  # Security trigger owns auth_version.


def check_version(record, expected):
    if record.user.updated_at != expected:
        raise Problem(409, "CONFLICT", "Hồ sơ đã thay đổi. Vui lòng tải lại trước khi lưu.")


def check_invited(record):
    if record.user.status == "LOCKED":
        raise Problem(403, "ACCOUNT_LOCKED", "Tài khoản nhân viên đang bị khóa.")
    if record.user.status != "INVITED" or record.activated_at:
        raise Problem(409, "CONFLICT", "Chỉ nhân viên đang chờ kích hoạt mới có thể nhận hoặc dùng mã.")


def mark_delivery(record, actor, status, message, action, sent_at=None):
    record.delivery_status = status
    record.delivery_message = message
    if sent_at is not None:
        record.last_sent_at = sent_at
    record.save(update_fields=["delivery_status", "delivery_message", "last_sent_at"])
    update_user(record)
    audit(record, actor, action, after={"Kết quả gửi thư": message})


def prepare_delivery(record, bucket, actor, *, initial):
    check_invited(record)
    try:
        return otp.reserve_locked(bucket, ACTIVATION), None
    except Problem as error:
        if error.status_code == 503 or (initial and error.status_code == 429):
            mark_delivery(record, actor, "FAILED", error.detail["message"], "STAFF_ACTIVATION_FAILED")
        return None, error


def finish_delivery(record, actor, reserved, *, initial):
    challenge, code, state = reserved
    delivered = mail.deliver(challenge, code)
    with transaction.atomic():
        otp.lock_bucket(record.user.email)
        record = get_record(record.pk, lock=True)
        current = OtpChallenge.objects.filter(pk=challenge.pk, nonce=challenge.nonce, used=False).exists()
        if not current or record.user.status != "INVITED":
            if initial:
                return record, None
            raise Problem(409, "CONFLICT", "Lời mời đã thay đổi trong khi gửi thư. Vui lòng tải lại.")
        if delivered:
            action = "STAFF_ACTIVATION_SENT" if initial else "STAFF_ACTIVATION_RESENT"
            mark_delivery(record, actor, "SENT", "Đã gửi mã kích hoạt. Mã có hiệu lực 2 phút.", action,
                          sent_at=challenge.expires_at - otp.TTL)
        else:
            mark_delivery(record, actor, "FAILED", "Gửi thư thất bại. Có thể gửi lại sau thời gian chờ.",
                          "STAFF_ACTIVATION_FAILED")
    if not delivered and not initial:
        raise mail.unavailable({key: state[key] for key in ("resendAvailableAt", "burstLockedUntil")})
    return record, state if delivered else None


def invite(actor, data):
    require_admin(actor)
    email, code = data["email"], data["staffCode"]
    try:
        with transaction.atomic():
            bucket = otp.lock_bucket(email)
            user = User.objects.create_user(email, full_name=data["fullName"], phone=data["phone"],
                                            role="STAFF", status="INVITED", permissions=sorted(set(data["permissions"])))
            record = StaffRecord.objects.create(user=user, code=code, notes=data["notes"], created_by=actor)
            audit(record, actor, "STAFF_CREATED", after={"Trạng thái": "INVITED", "Quyền": ", ".join(user.permissions)})
            reserved, error = prepare_delivery(record, bucket, actor, initial=True)
    except IntegrityError:
        fields = {}
        if User.objects.filter(email=email).exists():
            fields["email"] = "Email đã được sử dụng."
        if StaffRecord.objects.filter(code=code).exists():
            fields["staffCode"] = "Mã nhân viên đã được sử dụng."
        if fields:
            raise Problem(409, "CONFLICT", "Email hoặc mã nhân viên đã tồn tại.", fields)
        raise
    if error:
        return record, None
    return finish_delivery(record, actor, reserved, initial=True)


def resend_activation(email, actor=None):
    with transaction.atomic():
        bucket = otp.lock_bucket(email)
        record = records().select_for_update(of=("self", "user")).filter(user__email=email).first()
        if not record:
            raise Problem(404, "NOT_FOUND", "Không tìm thấy lời mời nhân viên.")
        reserved, error = prepare_delivery(record, bucket, actor, initial=False)
    if error:
        raise error
    return finish_delivery(record, actor, reserved, initial=False)


def activate(data):
    email = data["email"]
    with otp.verified_challenge(email, ACTIVATION, data["code"]):
        record = records().select_for_update(of=("self", "user")).filter(user__email=email).first()
        if not record:
            raise Problem(409, "CONFLICT", "Lời mời nhân viên không còn hiệu lực.")
        check_invited(record)
        record.activated_at = timezone.now()
        record.delivery_status = "NOT_REQUIRED"
        record.delivery_message = "Đã hoàn tất kích hoạt."
        record.save(update_fields=["activated_at", "delivery_status", "delivery_message"])
        update_user(record, password=make_password(data["password"]), status="ACTIVE")
        audit(record, record.user, "STAFF_ACTIVATED", before={"Trạng thái": "INVITED"}, after={"Trạng thái": "ACTIVE"})


@transaction.atomic
def edit(actor, key, data):
    require_admin(actor)
    record = get_record(key, lock=True)
    check_version(record, data["expectedUpdatedAt"])
    before = {"Họ tên": record.user.full_name, "Điện thoại": record.user.phone}
    changed_notes = record.notes != data["notes"]
    record.notes = data["notes"]
    record.save(update_fields=["notes"])
    update_user(record, full_name=data["fullName"], display_name=" ".join(data["fullName"].split()[-2:])[:80],
                phone=data["phone"])
    after = {"Họ tên": record.user.full_name, "Điện thoại": record.user.phone}
    if changed_notes:
        after["Ghi chú"] = "Đã thay đổi"
    audit(record, actor, "STAFF_UPDATED", before=before, after=after)
    return record


@transaction.atomic
def set_permissions(actor, key, data):
    require_admin(actor)
    record = get_record(key, lock=True)
    check_version(record, data["expectedUpdatedAt"])
    previous = record.user.permissions
    granted = sorted(set(data["permissions"]))
    update_user(record, permissions=granted)
    audit(record, actor, "STAFF_PERMISSIONS_UPDATED", data["reason"],
          before={"Quyền": ", ".join(previous)}, after={"Quyền": ", ".join(granted)})
    return record


@transaction.atomic
def set_lock(actor, key, data):
    require_admin(actor)
    email = get_record(key).user.email
    bucket = otp.lock_bucket(email)  # Same lock order as issuing and consuming an OTP.
    record = get_record(key, lock=True)
    check_version(record, data["expectedUpdatedAt"])
    previous = record.user.status
    locking = data["action"] == "LOCK"
    if locking == (previous == "LOCKED"):
        raise Problem(409, "CONFLICT", "Trạng thái hiện tại không cho phép thao tác này.")
    if locking:
        status = "LOCKED"
        OtpChallenge.objects.filter(bucket=bucket).update(used=True, digest="", credential_tag="", pending_password="", pending_name="")
        message = "Tài khoản đã khóa. Các mã cũ đã bị thu hồi."
    else:
        status = "ACTIVE" if record.activated_at else "INVITED"
        message = "Đã mở khóa." if record.activated_at else "Đã mở khóa. Vui lòng gửi lại mã kích hoạt mới."
    record.delivery_status = "NOT_REQUIRED"
    record.delivery_message = message
    record.save(update_fields=["delivery_status", "delivery_message"])
    update_user(record, status=status)
    audit(record, actor, "STAFF_LOCKED" if locking else "STAFF_UNLOCKED", data["reason"],
          before={"Trạng thái": previous}, after={"Trạng thái": status})
    return record
