from catalog.models import Category
from django.contrib.auth import HASH_SESSION_KEY, login, update_session_auth_hash
from django.contrib.auth.hashers import make_password
from django.db import transaction

from .access import may_enter_backoffice
from .errors import Problem
from .models import User


def sign_in(request, email, password, backoffice):
    user = User.objects.filter(email=email).first()
    if user is None:
        make_password(password)  # Match the cost of an incorrect password.
    if user is None or not user.check_password(password):
        raise Problem(401, "UNAUTHORIZED", "Email hoặc mật khẩu không đúng.")
    if not user.is_active:
        invited = user.status == "INVITED"
        raise Problem(403, "ACCOUNT_NOT_ACTIVATED" if invited else "ACCOUNT_LOCKED",
                      "Tài khoản chưa kích hoạt." if invited else "Tài khoản đang bị khóa.")
    if backoffice and not may_enter_backoffice(user):
        raise Problem(403, "FORBIDDEN", "Tài khoản này không có quyền vào cổng quản trị.")
    login(request, user, backend="django.contrib.auth.backends.ModelBackend")
    return user


def locked_owner(request):
    user = User.objects.select_for_update().get(pk=request.user.pk)
    if not user.is_active or user.get_session_auth_hash() != request.session.get(HASH_SESSION_KEY):
        raise Problem(401, "UNAUTHORIZED", "Phiên đã hết hiệu lực. Vui lòng đăng nhập lại.")
    return user


@transaction.atomic
def update_profile(request, fields):
    user = locked_owner(request)
    added = set(fields["category_ids"]) - set(user.category_ids)
    if added and Category.objects.filter(pk__in=added, status="ACTIVE").count() != len(added):
        raise Problem(400, "VALIDATION_ERROR", "Danh mục sở thích không khả dụng.", {"categoryIds": "Chọn danh mục công khai."})
    for key, value in fields.items():
        setattr(user, key, value)
    user.save(update_fields=[*fields, "updated_at"])
    return user


@transaction.atomic
def change_password(request, currentPassword, newPassword, confirmPassword):
    user = locked_owner(request)
    if not user.check_password(currentPassword):
        raise Problem(400, "VALIDATION_ERROR", "Mật khẩu hiện tại chưa đúng.", {"currentPassword": "Mật khẩu không đúng."})
    if currentPassword == newPassword:
        raise Problem(400, "VALIDATION_ERROR", "Hãy chọn mật khẩu mới.", {"newPassword": "Mật khẩu mới trùng mật khẩu cũ."})
    user.set_password(newPassword)
    user.save(update_fields=["password", "updated_at"])
    update_session_auth_hash(request, user)
