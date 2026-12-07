from django.urls import path

from . import views

urlpatterns = [
    path("admin/cities", views.AdminCities.as_view()),
    path("categories", views.Categories.as_view()),
    path("destinations", views.Destinations.as_view()),
    path("destinations/<str:key>", views.Destinations.as_view()),
    path("services", views.Services.as_view()),
    path("services/<str:key>", views.Services.as_view()),
    path("services/<str:key>/availability", views.Availability.as_view()),
]
for segment, view in (("categories", views.CategoryAdmin), ("destinations", views.DestinationAdmin),
                      ("services", views.ServiceAdmin)):
    urlpatterns += [
        path(f"admin/{segment}", view.as_view(http_method_names=["post", "options"])),
        path(f"admin/{segment}/<str:key>", view.as_view(http_method_names=["put", "options"])),
    ]
    if view is not views.CategoryAdmin:
        urlpatterns.append(path(f"admin/{segment}/<str:key>/status", view.as_view(http_method_names=["patch", "options"])))
