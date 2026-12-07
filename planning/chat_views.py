from rest_framework import serializers
from rest_framework.decorators import api_view
from rest_framework.response import Response

from accounts.serializers import InputSerializer
from accounts.views import inputs
from . import chat


class NewConversation(InputSerializer):
    itineraryId = serializers.UUIDField(required=False, allow_null=True)


class Message(InputSerializer):
    clientMessageId = serializers.UUIDField()
    content = serializers.CharField(min_length=1, max_length=2000)


@api_view(["GET", "POST"])
def conversations(request):
    if request.method == "GET":
        return Response([chat.data(row) for row in chat.conversations(request.user)])
    data = inputs(NewConversation, request.data)
    return Response(chat.create(request.user, data.get("itineraryId")), status=201)


@api_view(["POST"])
def message(request, key):
    data = inputs(Message, request.data)
    return Response(chat.send(request.user, key, client_id=data["clientMessageId"], question=data["content"]))


@api_view(["POST"])
def retry(request, key, turn):
    inputs(InputSerializer, request.data)
    return Response(chat.send(request.user, key, retry=turn))
