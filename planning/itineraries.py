from copy import deepcopy
from datetime import timedelta
from uuid import uuid4

from django.db import transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from accounts.errors import Problem
from catalog.queries import destinations
from staff.queries import page

from .models import DestinationReference, Itinerary
from .recommendations import group_cost
from .serializers import end_date, itinerary_data, totals

TTL = timedelta(hours=24)


def owned_rows(owner):
    return (
        Itinerary.objects.filter(request__owner=owner, deleted_at=None)
        .select_related("request")
        .prefetch_related("request__categories")
    )


def conflict():
    return Problem(409, "CONFLICT", "Lịch trình đã thay đổi. Vui lòng tải lại phiên bản mới nhất.")


def touch(row, *, working_copy_only=False):
    row.version += 1
    if working_copy_only:
        row.save(update_fields=["pending_days", "expires_at", "version"])
    else:
        row.save()


def locked(owner, key, expected=None):
    row = get_object_or_404(owned_rows(owner).select_for_update(of=("self",)), pk=key)
    if row.expires_at and row.expires_at <= timezone.now():
        if row.is_draft:
            raise Problem(410, "EXPIRED", "Bản nháp đã hết hạn sau 24 giờ. Vui lòng lập lịch trình mới.")
        row.pending_days = row.expires_at = None
        touch(row, working_copy_only=True)
    if expected is not None and row.version != expected:
        raise conflict()
    return row


@transaction.atomic
def detail(owner, key):
    return itinerary_data(locked(owner, key))


def history(owner, query):
    rows = owned_rows(owner).filter(is_draft=False)
    term = query["query"]
    if term:
        rows = rows.filter(
            Q(title__icontains=term) | Q(request__region__icontains=term) | Q(id__icontains=term)
        )
    return page(rows.order_by("-updated_at", "id"), query, lambda r: itinerary_data(r, history=True))


def working(row):
    return row.pending_days if row.pending_days is not None else row.days


def day_at(days, number):
    if not 1 <= number <= len(days):
        raise ValidationError({"dayNumber": "Ngày không thuộc lịch trình."})
    return days[number - 1]


def change_days(row, days):
    totals(days)
    if row.is_draft:
        row.days = days
    else:
        if row.pending_days is None:
            row.expires_at = timezone.now() + TTL
        row.pending_days = days
    touch(row, working_copy_only=not row.is_draft)
    return itinerary_data(row)


def refs(days):
    return {a["destinationId"] for d in days for a in d["activities"] if a["type"] == "DESTINATION"}


def current_places(ids):
    rows = destinations(False).select_for_update().filter(pk__in=ids).order_by("pk")
    places = {d.pk: d for d in rows}
    if set(places) != set(ids):
        raise ValidationError({"destinationId": "Địa điểm đã ẩn hoặc không còn hợp lệ."})
    return places


def retain(row, ids):
    DestinationReference.objects.bulk_create(
        [DestinationReference(itinerary=row, destination_id=key) for key in ids], ignore_conflicts=True
    )


def activity(data, day, index, places, req, *, key=None):
    dest = places.get(data["destinationId"])
    return {
        "id": str(key or uuid4()),
        "type": data["type"],
        "dayNumber": day,
        "orderIndex": index,
        "destinationId": dest.pk if dest else None,
        "destinationName": dest.name if dest else None,
        "estimatedGroupCostVnd": group_cost(dest, req) if dest else data.get("estimatedGroupCostVnd"),
        **{name: data[name] for name in ("title", "startTime", "endTime", "notes")},
    }


def no_overlap(items):
    ordered = sorted(items, key=lambda a: a["startTime"])
    if any(first["endTime"] > nxt["startTime"] for first, nxt in zip(ordered, ordered[1:])):
        raise ValidationError({"startTime": "Hoạt động bị chồng giờ trong cùng ngày."})


def position(items, key):
    for i, item in enumerate(items):
        if item["id"] == str(key):
            return i
    raise Problem(404, "NOT_FOUND", "Hoạt động không thuộc ngày đã chọn.")


@transaction.atomic
def upsert(owner, key, data):
    row = locked(owner, key, data["expectedVersion"])
    days = deepcopy(working(row))
    number = data["dayNumber"]
    items = day_at(days, number)["activities"]
    dest_id = data["destinationId"]
    places = current_places([dest_id]) if dest_id else {}
    index = position(items, data["id"]) if data.get("id") else len(items)
    item = activity(data, number, index, places, row.request, key=data.get("id"))
    if index == len(items):
        items.append(item)
    else:
        items[index] = item
    no_overlap(items)
    retain(row, places)
    return change_days(row, days)


@transaction.atomic
def reorder(owner, key, activity_id, data):
    row = locked(owner, key, data["expectedVersion"])
    days = deepcopy(working(row))
    items = day_at(days, data["dayNumber"])["activities"]
    i = position(items, activity_id)
    if data["action"] == "DELETE":
        items.pop(i)
    else:
        j = i + (1 if data["action"] == "MOVE_DOWN" else -1)
        if not 0 <= j < len(items):
            return itinerary_data(row)
        items[i], items[j] = items[j], items[i]
    for order, item in enumerate(items):
        item["orderIndex"] = order
    return change_days(row, days)


@transaction.atomic
def save(owner, key, data):
    row = locked(owner, key, data["expectedVersion"])
    row.days = working(row)
    current_places(refs(row.days))
    row.title = data.get("title", row.title)
    row.is_draft = False
    row.pending_days = row.expires_at = None
    touch(row)
    return itinerary_data(row)


@transaction.atomic
def discard(owner, key, data):
    row = locked(owner, key, data.get("expectedVersion"))
    if row.pending_days is not None:
        if "expectedVersion" not in data:
            raise ValidationError({"expectedVersion": "Cần phiên bản trước khi hủy các thay đổi."})
        row.pending_days = row.expires_at = None
        touch(row, working_copy_only=True)
    return itinerary_data(row)


@transaction.atomic
def clone(owner, key, data):
    source = locked(owner, key, data.get("expectedVersion"))
    start = data.get("newStartDate", source.start_date)
    end_date(start, source.request.days_count)
    days = deepcopy(source.days)
    dest_ids = refs(days)
    current_places(dest_ids)
    for day in days:
        day["date"] = (start + timedelta(days=day["dayNumber"] - 1)).isoformat()
        for item in day["activities"]:
            item["id"] = str(uuid4())
    row = Itinerary.objects.create(
        request=source.request, title=data["title"], start_date=start, days=days, is_draft=False
    )
    retain(row, dest_ids)
    return itinerary_data(row)


@transaction.atomic
def delete(owner, key, data):
    row = locked(owner, key, data.get("expectedVersion"))
    if "expectedVersion" not in data:
        raise ValidationError({"expectedVersion": "Cần phiên bản trước khi xóa lịch trình."})
    row.deleted_at = timezone.now()
    touch(row)
