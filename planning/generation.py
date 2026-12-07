import hashlib
import json
from copy import deepcopy
from datetime import timedelta

from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from accounts.errors import Problem

from . import itineraries as plans
from . import providers, usage
from .context import catalog_context, day_context, plan_criteria, ranked, safe_text
from .models import DayPreview, Itinerary, TripRequest
from .recommendations import candidates, group_cost, owned
from .serializers import ActivityFields, criteria, itinerary_data, totals


def provider_error():
    return Problem(502, "AI_ERROR", "AI trả về dữ liệu lịch trình không hợp lệ. Vui lòng thử lại.")


def call_provider(mode, request_data, places, *args):
    fields = catalog_context(places)
    request_data = plan_criteria(request_data)
    provider = providers.get_provider()
    try:
        if mode == "generate":
            return provider.generate(request_data, fields)
        return provider.preview(request_data, fields, *args)
    except (TimeoutError, OSError) as exc:
        raise Problem(
            503, "AI_ERROR", "Chưa nhận được phản hồi từ AI. Dữ liệu hiện tại vẫn được giữ."
        ) from exc


def normalize(raw, number, places, req):
    if not isinstance(raw, list) or not 1 <= len(raw) <= 100:
        raise provider_error()
    result = []
    try:
        for index, value in enumerate(raw):
            field = ActivityFields(data=value)
            field.is_valid(raise_exception=True)
            data = field.validated_data
            if data["destinationId"] is not None and data["destinationId"] not in places:
                raise provider_error()
            result.append(plans.activity(data, number, index, places, req))
        plans.no_overlap(result)
        ids = [item["destinationId"] for item in result if item["destinationId"]]
        if not ids or len(ids) != len(set(ids)) or result != sorted(result, key=lambda item: item["startTime"]):
            raise provider_error()
    except ValidationError as exc:
        raise provider_error() from exc
    return result


def check_candidates(req, selected):
    rows = candidates(req)
    if selected:
        rows = rows.filter(pk__in=selected)
    if len(set(selected)) > 40:
        raise ValidationError({"selectedDestinationIds": "Chọn tối đa 40 địa điểm cho một lượt tạo."})
    pool = ranked(req, rows)[:40]
    if not pool or (selected and len(pool) != len(set(selected))):
        raise ValidationError(
            {"selectedDestinationIds": "Chọn địa điểm công khai trong khu vực của chuyến đi."}
        )
    return pool


def current_candidates(req, pool):
    expected = {dest.pk: dest.version for dest in pool}
    places = {dest.pk: dest for dest in candidates(req).select_for_update().filter(pk__in=expected).order_by("pk")}
    if any(expected[key] != dest.version for key, dest in places.items()):
        raise Problem(409, "CONFLICT", "Thông tin địa điểm vừa thay đổi. Vui lòng tạo lại gợi ý.")
    return places


def reusable(req, fingerprint):
    return (
        Itinerary.objects.filter(
            request=req,
            generation_key=fingerprint,
            is_draft=True,
            expires_at__gt=timezone.now(),
            deleted_at=None,
        )
        .order_by("-created_at")
        .first()
    )


def generate(owner, key, selected):
    req = owned(owner, key)
    pool = check_candidates(req, selected)
    fingerprint = hashlib.sha256(json.dumps(sorted(set(selected))).encode()).hexdigest()
    existing = reusable(req, fingerprint)
    if existing:
        return itinerary_data(existing)
    with transaction.atomic():
        TripRequest.objects.select_for_update().get(pk=req.pk, owner=owner)
        existing = reusable(req, fingerprint)
        if existing:
            return itinerary_data(existing)
        call = usage.begin(owner, "generate")
    try:
        raw = call_provider("generate", {**criteria(req), "preferences": list(req.categories.values_list("name", flat=True))}, pool)
        if not isinstance(raw, list) or len(raw) != req.days_count:
            raise provider_error()
        with transaction.atomic():
            TripRequest.objects.select_for_update().get(pk=req.pk, owner=owner)
            usage.accept(call)
            existing = reusable(req, fingerprint)
            if existing:
                return itinerary_data(existing)
            places = current_candidates(req, pool)
            days = [
                {
                    "dayNumber": i,
                    "date": (req.start_date + timedelta(days=i - 1)).isoformat(),
                    "activities": normalize(items, i, places, req),
                }
                for i, items in enumerate(raw, 1)
            ]
            check_repeated_visits(days)
            within_budget(days, req)
            row = Itinerary.objects.create(
                request=req,
                title=f"Hành trình {req.region} {req.days_count} ngày",
                start_date=req.start_date,
                days=days,
                generation_key=fingerprint,
                expires_at=timezone.now() + plans.TTL,
            )
            plans.retain(row, plans.refs(days))
            return itinerary_data(row)
    except Exception as exc:
        usage.fail(call, exc)
        raise


def check_repeated_visits(days):
    seen = set()
    for day in days:
        for activity in day["activities"]:
            if activity["type"] == "DESTINATION":
                key = (activity["destinationId"], " ".join(activity["title"].casefold().split()))
                if key in seen:
                    raise provider_error()
                seen.add(key)


def within_budget(days, req):
    if totals(days)[0] > req.budget_vnd:
        raise Problem(422, "AI_ERROR", "Lịch đề xuất vượt ngân sách tham quan cả đoàn. Hãy chọn điểm khác hoặc điều chỉnh ngân sách.")


def preview(owner, key, number, data):
    with transaction.atomic():
        row = plans.locked(owner, key, data.get("expectedVersion"))
        version = row.version
        before = plans.day_at(plans.working(row), number)
        request_data = criteria(row.request)
        request_data.update(startDate=row.start_date.isoformat(), endDate=plans.working(row)[-1]["date"])
        request_data["preferences"] = list(row.request.categories.values_list("name", flat=True))
        other_days = [d for d in plans.working(row) if d["dayNumber"] != number]
        request_data["remainingBudgetVnd"] = max(0, row.request.budget_vnd - totals(other_days)[0])
        request_data["otherVisits"] = [{"id": a["destinationId"], "activity": safe_text(a["title"],140)}
                                      for d in other_days for a in d["activities"] if a["destinationId"]][:100]
        pool = check_candidates(row.request, [])
        signature = [data["prompt"], [(d.pk, d.version) for d in pool]]
        digest = hashlib.sha256(json.dumps(signature).encode()).hexdigest()
        cached = DayPreview.objects.filter(itinerary=row, day_number=number, version=version, prompt_hash=digest).first()
        if cached:
            return preview_data(key, number, before, cached.activities, data["prompt"])
        call = usage.begin(owner, "preview")
    try:
        raw = call_provider("preview", request_data, pool, day_context(before), safe_text(data["prompt"], 2000))
        with transaction.atomic():
            row = plans.locked(owner, key, version)
            usage.accept(call)
            places = current_candidates(row.request, pool)
            after = normalize(raw, number, places, row.request)
            proposed = [{"activities": after} if d["dayNumber"] == number else d for d in plans.working(row)]
            for other in plans.working(row):
                if other["dayNumber"] != number:
                    check_repeated_visits([other, {"activities": after}])
            within_budget(proposed, row.request)
            DayPreview.objects.update_or_create(
                itinerary=row, day_number=number, defaults={"version": version, "activities": after, "prompt_hash": digest}
            )
            return preview_data(key, number, before, after, data["prompt"])
    except Exception as exc:
        usage.fail(call, exc)
        raise


def preview_data(key, number, before, after, prompt):
    return {
        "itineraryId": str(key),
        "dayNumber": number,
        "date": before["date"],
        "prompt": prompt,
        "beforeActivities": before["activities"],
        "afterActivities": after,
        "beforeTotalVnd": totals([before])[0],
        "afterTotalVnd": totals([{"activities": after}])[0],
        "disclaimer": "Chi phí tham khảo cho toàn đoàn, chưa tạo đặt chỗ.",
    }


@transaction.atomic
def apply(owner, key, number, data):
    row = plans.locked(owner, key, data["expectedVersion"])
    days = deepcopy(plans.working(row))
    day = plans.day_at(days, number)
    saved = DayPreview.objects.filter(itinerary=row, day_number=number, version=row.version).first()
    if not saved or saved.activities != data["activities"]:
        raise Problem(409, "CONFLICT", "Bản xem trước không còn khớp. Vui lòng tạo lại bản xem trước.")
    day["activities"] = saved.activities
    places = plans.current_places(plans.refs([day]))
    for item in saved.activities:
        dest = places.get(item["destinationId"])
        if dest and (
            dest.name != item["destinationName"]
            or group_cost(dest, row.request) != item["estimatedGroupCostVnd"]
        ):
            raise Problem(409, "CONFLICT", "Thông tin địa điểm đã thay đổi. Vui lòng tạo lại bản xem trước.")
    plans.retain(row, places)
    saved.delete()
    return plans.change_days(row, days)
