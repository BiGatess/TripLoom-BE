from django.urls import path
from django.views.decorators.cache import never_cache

from . import views

urlpatterns = [
    path(route, never_cache(view)) for route, view in [
        ("admin/staff", views.collection),
        ("admin/staff/<str:key>", views.detail),
        ("admin/staff/<str:key>/permissions", views.permissions),
        ("admin/staff/<str:key>/lock-state", views.lock_state),
        ("admin/staff/<str:key>/resend-activation", views.resend),
        ("auth/staff/activate", views.activate),
        ("admin/audit-logs", views.audit_log),
    ]
]
