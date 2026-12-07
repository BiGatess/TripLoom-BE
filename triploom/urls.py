from django.urls import include, path

urlpatterns = [path("api/v1/", include("accounts.urls")), path("api/v1/", include("staff.urls")),
               path("api/v1/", include("catalog.urls")), path("api/v1/", include("feedback.urls")),
               path("api/v1/", include("planning.urls")), path("api/v1/", include("bookings.urls"))]

handler404 = "accounts.errors.route_not_found"
