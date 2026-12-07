from rest_framework.decorators import api_view
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.access import StaffModuleAccess
from accounts.serializers import InputSerializer
from accounts.views import inputs

from . import services
from .models import Favorite
from .serializers import Decision, ReviewInput, ReviewQuery, review_data


@api_view(["GET"])
def favorites(request):
    return Response(services.favorites(request.user))


@api_view(["PUT", "DELETE"])
def favorite(request, key):
    inputs(InputSerializer, request.data)
    if request.method == "PUT":
        services.add_favorite(request.user, key)
    else:
        Favorite.objects.filter(owner=request.user, destination_id=key).delete()
    return Response({"isFavorite": request.method == "PUT"})


@api_view(["GET", "PUT"])
def mine(request):
    if request.method == "PUT":
        return Response(services.upsert(request.user, inputs(ReviewInput, request.data)))
    return Response(
        [review_data(row, personal=True) for row in services.reviews().filter(owner=request.user)]
    )


class Moderation(APIView):
    permission_classes = [StaffModuleAccess]
    required_staff_permission = "STAFF_REVIEW"

    def get(self, request):
        return Response(services.queue(inputs(ReviewQuery, request.query_params)))

    def post(self, request, key):
        return Response(services.moderate(request.user, key, inputs(Decision, request.data)))
