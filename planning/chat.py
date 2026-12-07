"""Conversation persistence and ownership. Each turn owns one question and at most one answer."""
from django.db import transaction
from django.db.models import Prefetch
from django.shortcuts import get_object_or_404
from django.utils import timezone

from accounts.errors import Problem
from staff.serializers import timestamp
from . import itineraries, providers, usage
from .context import chat_context
from .models import ChatTurn, Conversation

def conversations(owner):
    return Conversation.objects.filter(owner=owner).select_related("itinerary__request").prefetch_related(
        Prefetch("turns", queryset=ChatTurn.objects.select_related("invocation"))).order_by("-updated_at", "id")


def linked(conv):
    row = conv.itinerary
    if (row and row.request.owner_id == conv.owner_id and not row.deleted_at and
            not (row.is_draft and row.expires_at <= timezone.now())):
        return row
    return None


def data(conv):
    row = linked(conv)
    messages = []
    for turn in conv.turns.all():
        pending = turn.invocation.outcome == "RUNNING" and turn.invocation.deadline > timezone.now()
        status = "SENT" if turn.answered_at else "PENDING" if pending else "ERROR"
        messages.append({"id": str(turn.pk), "clientMessageId": str(turn.client_id), "conversationId": str(conv.pk),
                         "sender": "USER", "content": turn.question, "status": status,
                         "errorMessage": (turn.error or "Lượt trả lời bị gián đoạn. Bạn có thể thử lại.") if status == "ERROR" else "",
                         "createdAt": timestamp(turn.created_at)})
        if turn.answered_at:
            messages.append({"id": str(turn.answer_id), "conversationId": str(conv.pk), "sender": "AI",
                             "content": turn.answer, "status": "SENT", "createdAt": timestamp(turn.answered_at)})
    return {"id": str(conv.pk), "ownerId": str(conv.owner_id), "title": conv.title,
            "itineraryId": str(row.pk) if row else None, "itineraryTitle": row.title if row else None,
            "itineraryIsDraft": bool(row and row.is_draft), "itineraryLinked": bool(row),
            "messages": messages, "updatedAt": timestamp(conv.updated_at)}


def detail(owner, key):
    return data(get_object_or_404(conversations(owner), pk=key))


@transaction.atomic
def create(owner, itinerary_id):
    if itinerary_id:
        row = itineraries.locked(owner, itinerary_id)
        conv, _ = Conversation.objects.get_or_create(owner=owner, itinerary=row, defaults={"title": row.title})
    else:
        conv = Conversation.objects.create(owner=owner)
    return data(conv)


def send(owner, key, *, client_id=None, question=None, retry=None):
    with transaction.atomic():
        conv = get_object_or_404(Conversation.objects.select_for_update().filter(owner=owner), pk=key)
        if retry:
            turn = get_object_or_404(conv.turns, pk=retry)
        else:
            turn = conv.turns.filter(client_id=client_id).first()
        if turn:
            if question is not None and turn.question != question:
                raise Problem(409, "CONFLICT", "Khóa gửi đã được dùng cho nội dung khác.")
            if turn.answered_at or not retry:
                return detail(owner, key)
            if conv.turns.exclude(pk=turn.pk).filter(created_at__gte=turn.created_at).exists():
                raise Problem(409, "CONFLICT", "Hội thoại đã có câu hỏi mới. Hãy gửi lại thành một câu hỏi riêng.")
        row = linked(conv)
        if row:
            row = itineraries.locked(owner, row.pk)
        call = usage.begin(owner, "chat")
        if turn:
            turn.invocation, turn.error = call, ""
            turn.save(update_fields=["invocation", "error"])
        else:
            turn = conv.turns.create(question=question, client_id=client_id, invocation=call)
        if conv.title == "Hội thoại mới":
            conv.title = turn.question[:80]
        conv.save(update_fields=["title", "updated_at"])
        version = row.version if row else None
    try:
        answer = providers.get_provider().chat(chat_context(turn, row))
        if not isinstance(answer, str) or not 1 <= len(answer.strip()) <= 4000:
            raise Problem(502, "AI_ERROR", "Nội dung phản hồi chưa hợp lệ.")
        with transaction.atomic():
            current = get_object_or_404(Conversation.objects.select_for_update().filter(owner=owner), pk=key)
            if row:
                itineraries.locked(owner, row.pk, version)
            usage.accept(call)
            if not ChatTurn.objects.filter(pk=turn.pk, invocation=call, answered_at=None).update(
                    answer=answer.strip(), answered_at=timezone.now()):
                raise Problem(409, "CONFLICT", "Lượt xử lý đã thay đổi. Vui lòng mở lại hội thoại.")
            current.save(update_fields=["updated_at"])
    except Exception as exc:
        usage.fail(call, exc)
        msg = str(exc.detail["message"]) if isinstance(exc, Problem) else "Chưa thể trả lời theo ngữ cảnh hiện tại."
        ChatTurn.objects.filter(pk=turn.pk, invocation=call, answered_at=None).update(error=msg[:300])
        raise Problem(exc.status_code if isinstance(exc, Problem) else 503, "AI_ERROR", msg,
                      meta={"failedUserMessageId": str(turn.pk), "requestId": str(call.pk)}) from None
    return detail(owner, key)
