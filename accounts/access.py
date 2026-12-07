from rest_framework.authentication import SessionAuthentication
from rest_framework.permissions import SAFE_METHODS, BasePermission


from .models import STAFF_PERMISSIONS


class AdminOnly(BasePermission):
    def has_permission(self, request, view):
        user = request.user
        return user.is_authenticated and user.is_active and user.role == "ADMIN"


class StaffModuleAccess(BasePermission):
    """Views declare one required_staff_permission; undeclared capabilities are denied."""
    def has_permission(self, request, view):
        code = getattr(view, "required_staff_permission", None)
        user = request.user
        return can_manage_module(user, code) and (user.role == "ADMIN" or code != "STAFF_PAYMENT_VIEW" or request.method in SAFE_METHODS)


def can_manage_module(user, code):
    return (may_enter_backoffice(user) and code in STAFF_PERMISSIONS
            and (user.role == "ADMIN" or code in user.permissions))


class CookieAuthentication(SessionAuthentication):
    def authenticate(self, request):
        # DRF normally skips CSRF for anonymous requests including login.
        self.enforce_csrf(request)
        user = request._request.user
        return (user, None) if user.is_authenticated and user.is_active else None

    def authenticate_header(self, request):
        return "Session"


def may_enter_backoffice(user):
    return user.is_authenticated and user.is_active and user.role in {"ADMIN", "STAFF"}
