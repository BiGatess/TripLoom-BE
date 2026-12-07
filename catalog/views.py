from django.shortcuts import get_object_or_404
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from feedback.services import details, with_feedback
from accounts.access import AdminOnly, StaffModuleAccess, can_manage_module
from accounts.views import inputs
from . import queries, serializers as s, services
from .models import City, Destination, TravelService


class PublicView(APIView):
    permission_classes = [AllowAny]


class AdminCities(APIView):
    permission_classes = [AdminOnly]

    def get(self, request):
        return Response(list(City.objects.order_by("name").values_list("name", flat=True)))

    def post(self, request):
        data = inputs(s.CityInput, request.data)
        return Response({"name": services.create_city(request.user, data["name"]).name}, status=201)


class Categories(PublicView):
    def get(self, request):
        query = inputs(s.CategoryQuery, request.query_params)
        return Response(queries.list_categories(query, queries.hidden_access(request.user, query)))


class Destinations(PublicView):
    def get(self, request, key=None):
        query = inputs(s.HiddenQuery if key else s.DestinationQuery, request.query_params)
        hidden = queries.hidden_access(request.user, query, "STAFF_DESTINATION")
        if key is None:
            return Response(queries.list_destinations(query, hidden, request.user))
        row = get_object_or_404(with_feedback(queries.destinations(hidden), request.user), pk=key)
        related = queries.services(hidden and can_manage_module(request.user, "STAFF_SERVICE"))
        items = related.filter(destination_id=key).defer("gallery_urls").order_by("name", "id")
        return Response({"destination": s.destination_data(row, True), "services": [s.service_data(item) for item in items],
                         **details(row, request.user)})


class Services(PublicView):
    def get(self, request, key=None):
        query = inputs(s.HiddenQuery if key else s.ServiceQuery, request.query_params)
        hidden = queries.hidden_access(request.user, query, "STAFF_SERVICE")
        if key is None:
            return Response(queries.list_services(query, hidden))
        return Response(s.service_data(get_object_or_404(queries.services(hidden), pk=key), True))


class Availability(PublicView):
    def get(self, request, key):
        query = inputs(s.DateQuery, request.query_params)
        return Response(queries.availability(key, query["service_date"]))


class CategoryAdmin(APIView):
    permission_classes = [AdminOnly]

    def post(self, request):
        row = services.save_category(request.user, inputs(s.CategoryInput, request.data))
        return Response(s.category_data(row), status=201)

    def put(self, request, key):
        row = services.save_category(request.user, inputs(s.CategoryInput, request.data), key)
        return Response(s.category_data(row))


class ListingAdmin(APIView):
    permission_classes = [StaffModuleAccess]

    def post(self, request):
        row = services.save_listing(request.user, self.model, inputs(self.form, request.data))
        return Response(self.serialize(row, True), status=201)

    def put(self, request, key):
        row = services.save_listing(request.user, self.model, inputs(self.form, request.data), key)
        return Response(self.serialize(row, True))

    def patch(self, request, key):
        row = services.save_listing(request.user, self.model, inputs(s.StatusInput, request.data), key, status_only=True)
        return Response(self.serialize(row, True))


class DestinationAdmin(ListingAdmin):
    model = Destination
    form = s.DestinationInput
    def serialize(self, row, detail):
        annotated = with_feedback(queries.destinations(True), self.request.user).get(pk=row.pk)
        return s.destination_data(annotated, detail)
    required_staff_permission = "STAFF_DESTINATION"


class ServiceAdmin(ListingAdmin):
    model = TravelService
    form = s.ServiceInput
    serialize = staticmethod(s.service_data)
    required_staff_permission = "STAFF_SERVICE"
