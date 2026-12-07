from rest_framework.decorators import api_view
from rest_framework.response import Response

from accounts.views import inputs

from . import generation, itineraries, recommendations
from . import serializers as s


@api_view(["POST"])
def create_request(request):
    return Response(recommendations.create(request.user, inputs(s.TripInput, request.data)), status=201)


@api_view(["GET"])
def recommend(request, key):
    return Response(recommendations.recommend(recommendations.owned(request.user, key), request.user))


@api_view(["POST"])
def generate(request, key):
    data = inputs(s.Generate, request.data)
    return Response(generation.generate(request.user, key, data["selectedDestinationIds"]))


@api_view(["GET"])
def history(request):
    return Response(itineraries.history(request.user, inputs(s.ListQuery, request.query_params)))


@api_view(["GET", "DELETE"])
def itinerary(request, key):
    if request.method == "DELETE":
        itineraries.delete(request.user, key, inputs(s.OptionalVersion, request.data))
        return Response(status=204)
    return Response(itineraries.detail(request.user, key))


@api_view(["POST"])
def activity(request, key):
    return Response(itineraries.upsert(request.user, key, inputs(s.ActivityInput, request.data)))


@api_view(["PATCH"])
def action(request, key, activity_id):
    return Response(itineraries.reorder(request.user, key, activity_id, inputs(s.Action, request.data)))


@api_view(["POST"])
def preview(request, key, day):
    return Response(generation.preview(request.user, key, day, inputs(s.PreviewInput, request.data)))


@api_view(["POST"])
def apply(request, key, day):
    return Response(generation.apply(request.user, key, day, inputs(s.Apply, request.data)))


@api_view(["POST"])
def save(request, key):
    return Response(itineraries.save(request.user, key, inputs(s.Save, request.data)))


@api_view(["POST"])
def discard(request, key):
    return Response(itineraries.discard(request.user, key, inputs(s.OptionalVersion, request.data)))


@api_view(["POST"])
def clone(request, key):
    return Response(itineraries.clone(request.user, key, inputs(s.Clone, request.data)), status=201)
