from django.urls import path
from . import payment_admin, views
from .sepay import webhook

urlpatterns = [
    path("admin/payments", payment_admin.Payments.as_view()),
    path("admin/payment-events", payment_admin.Transfers.as_view()),
    path("admin/payment-events/<int:key>", payment_admin.TransferDetail.as_view()),
    path("admin/payment-events/<int:key>/reconcile", payment_admin.Reconcile.as_view()),
    path("payments/sepay/webhook", webhook, name="sepay-webhook"),
    path("bookings", views.bookings),
    path("bookings/<str:key>", views.detail),
    path("bookings/<str:key>/cancel", views.cancel),
    path("payments/booking/<str:key>/status", views.detail),
    path("admin/bookings", views.SupportList.as_view()),
    path("admin/bookings/<str:key>", views.SupportDetail.as_view()),
    path("admin/bookings/<str:key>/notes", views.SupportNote.as_view()),
    path("admin/bookings/<str:key>/cancel", views.SupportCancel.as_view()),
]
