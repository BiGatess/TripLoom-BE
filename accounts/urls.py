from django.urls import path
from django.views.decorators.cache import never_cache

from . import views

urlpatterns = [
    path(route, never_cache(view)) for route, view in [
        ("auth/session", views.session),
        ("auth/login", views.login_view),
        ("auth/logout", views.logout_view),
        ("auth/register", views.register),
        ("auth/register/verify", views.verify_register),
        ("auth/password-reset/request", views.request_reset),
        ("auth/password-reset/confirm", views.confirm_reset),
        ("auth/change-password", views.change_password),
        ("auth/otp/state", views.otp_state),
        ("auth/otp/resend", views.resend),
        ("profile", views.profile),
    ]
]
