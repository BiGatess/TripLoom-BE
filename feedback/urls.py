from django.urls import path

from . import views

urlpatterns = [
    path("favorites", views.favorites),
    path("favorites/<str:key>", views.favorite),
    path("reviews/mine", views.mine),
    path("admin/reviews", views.Moderation.as_view(http_method_names=["get", "options"])),
    path(
        "admin/reviews/<uuid:key>/moderate", views.Moderation.as_view(http_method_names=["post", "options"])
    ),
]
