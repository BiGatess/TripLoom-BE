"""Persist a short lease before external I/O and fence the result on commit."""
from datetime import timedelta
import logging

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from accounts.errors import Problem
from accounts.models import User
from .models import AIInvocation


@transaction.atomic
def begin(owner, operation):
    if not User.objects.select_for_update(no_key=True).filter(pk=owner.pk, status="ACTIVE").exists():
        raise Problem(403, "FORBIDDEN", "Tài khoản không có quyền dùng AI.")
    now = timezone.now()
    calls = AIInvocation.objects.filter(owner=owner)
    calls.filter(outcome="RUNNING", deadline__lte=now).update(outcome="EXPIRED")
    if calls.filter(outcome="RUNNING").exists():
        raise Problem(409, "CONFLICT", "Một yêu cầu AI đang xử lý. Vui lòng đợi trước khi thử lại.")
    if calls.filter(started_at__gte=now-timedelta(minutes=1)).count() >= settings.AI_CALLS_PER_MINUTE:
        raise Problem(429, "AI_ERROR", "Bạn đã dùng hết số lượt AI trong một phút. Vui lòng thử lại sau.")
    return AIInvocation.objects.create(owner=owner, operation=operation, deadline=now+timedelta(seconds=settings.AI_TIMEOUT_SECONDS+20))


def accept(call):
    if not User.objects.select_for_update(no_key=True).filter(pk=call.owner_id, status="ACTIVE").exists():
        raise Problem(403, "FORBIDDEN", "Tài khoản không còn quyền lưu kết quả AI.")
    if not AIInvocation.objects.filter(pk=call.pk, outcome="RUNNING", deadline__gt=timezone.now()).update(outcome="OK"):
        raise Problem(409, "CONFLICT", "Yêu cầu AI đã hết hạn. Vui lòng tải lại trước khi thử lại.")


def fail(call, error):
    AIInvocation.objects.filter(pk=call.pk, outcome="RUNNING").update(outcome="ERROR")
    logging.getLogger(__name__).info("AI request=%s action=%s result=%s", call.pk, call.operation, type(error).__name__)
    if isinstance(error, Problem):
        error.detail["meta"]["requestId"] = str(call.pk)
