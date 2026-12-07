from rest_framework.decorators import api_view
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.access import StaffModuleAccess
from accounts.views import inputs
from . import services
from .serializers import BookingQuery, Cancellation, CreateBooking, Note


@api_view(["GET", "POST"])
def bookings(request):
    if request.method == "GET":
        return Response(services.listing(request.user, inputs(BookingQuery, request.query_params)))
    result, created = services.create(request.user, inputs(CreateBooking, request.data), request.headers.get("Idempotency-Key"))
    return Response(result, status=201 if created else 200)


@api_view(["GET"])
def detail(request, key):
    return Response(services.detail(request.user, key))


@api_view(["POST"])
def cancel(request, key):
    return Response(services.cancel(request.user, key, inputs(Cancellation, request.data)["reason"]))


class Support(APIView):
    permission_classes = [StaffModuleAccess]
    required_staff_permission = "STAFF_BOOKING"


class SupportList(Support):
    def get(self, request):
        return Response(services.listing(request.user, inputs(BookingQuery, request.query_params), staff=True))


class SupportDetail(Support):
    def get(self, request, key):
        return Response(services.detail(request.user, key, staff=True))


class SupportCancel(Support):
    def post(self, request, key):
        return Response(services.cancel(request.user, key, inputs(Cancellation, request.data)["reason"], staff=True))


class SupportNote(Support):
    def post(self, request, key):
        return Response(services.add_note(request.user, key, inputs(Note, request.data)["content"]))
