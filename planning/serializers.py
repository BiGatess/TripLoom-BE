from datetime import date, timedelta

from django.utils import timezone
from rest_framework import serializers

from accounts.serializers import InputSerializer
from catalog.models import MAX_VND
from staff.serializers import PageQuery, timestamp

from .models import PACES


def end_date(start, days):
    if (date.max - start).days < days - 1:
        raise serializers.ValidationError({"startDate": "Ngày kết thúc vượt phạm vi hợp lệ."})
    return start + timedelta(days=days - 1)


def ids():
    return serializers.ListField(child=serializers.CharField(max_length=40), max_length=100, default=list)


class TripInput(InputSerializer):
    region = serializers.CharField(max_length=100)
    startDate = serializers.DateField(source="start_date")
    daysCount = serializers.IntegerField(source="days_count", min_value=1, max_value=14)
    partySize = serializers.IntegerField(source="party_size", min_value=1, max_value=50)
    budgetVnd = serializers.IntegerField(source="budget_vnd", min_value=0, max_value=MAX_VND)
    budgetScopeNote = serializers.CharField(max_length=1000, required=False, allow_blank=True)
    categoryIds = ids()
    pace = serializers.ChoiceField(choices=PACES)
    notes = serializers.CharField(max_length=2000, allow_blank=True, default="")


class Generate(InputSerializer):
    selectedDestinationIds = ids()


class Version(InputSerializer):
    expectedVersion = serializers.IntegerField(min_value=1)


class OptionalVersion(InputSerializer):
    expectedVersion = serializers.IntegerField(min_value=1, required=False)


class Save(Version):
    title = serializers.CharField(min_length=2, max_length=150, required=False)


class Clone(OptionalVersion):
    title = serializers.CharField(min_length=2, max_length=150)
    newStartDate = serializers.DateField(required=False)


class ListQuery(PageQuery):
    page_size = serializers.IntegerField(min_value=1, max_value=100, default=8)


class ActivityFields(InputSerializer):
    type = serializers.ChoiceField(choices=("DESTINATION", "REST_NOTE"))
    destinationId = serializers.CharField(allow_null=True, max_length=40)
    title = serializers.CharField(max_length=200)
    startTime = serializers.RegexField(r"\A(?:[01]\d|2[0-3]):[0-5]\d\Z")
    endTime = serializers.RegexField(r"\A(?:[01]\d|2[0-3]):[0-5]\d\Z")
    notes = serializers.CharField(allow_blank=True, max_length=2000)

    def validate(self, data):
        if data["startTime"] >= data["endTime"]:
            raise serializers.ValidationError({"endTime": "Giờ kết thúc phải sau giờ bắt đầu."})
        if (data["type"] == "DESTINATION") != bool(data["destinationId"]):
            raise serializers.ValidationError(
                {"destinationId": "Liên kết địa điểm không phù hợp với loại hoạt động."}
            )
        return data


class ActivityInput(ActivityFields, Version):
    id = serializers.UUIDField(required=False)
    dayNumber = serializers.IntegerField(min_value=1, max_value=14)
    estimatedGroupCostVnd = serializers.IntegerField(allow_null=True, min_value=0, max_value=MAX_VND)


class Action(Version):
    dayNumber = serializers.IntegerField(min_value=1, max_value=14)
    action = serializers.ChoiceField(choices=("MOVE_UP", "MOVE_DOWN", "DELETE"))


class PreviewInput(OptionalVersion):
    prompt = serializers.CharField(min_length=3, max_length=2000)


class Apply(Version):
    activities = serializers.ListField(child=serializers.DictField(), max_length=100)


def criteria(row):
    return {
        "id": str(row.pk),
        "region": row.region,
        "startDate": row.start_date.isoformat(),
        "endDate": end_date(row.start_date, row.days_count).isoformat(),
        "daysCount": row.days_count,
        "partySize": row.party_size,
        "budgetVnd": row.budget_vnd,
        "pace": row.pace,
        "notes": row.notes,
        "categoryIds": [category.pk for category in row.categories.all()],
        "budgetScopeNote": f"Ngân sách hoạt động tham quan toàn đoàn {row.party_size} khách trong {row.days_count} ngày, "
        "không mặc nhiên bao gồm vé máy bay, khách sạn, ăn uống và di chuyển ngoài danh mục.",
        "createdAt": timestamp(row.created_at),
    }


def totals(days):
    costs = [item["estimatedGroupCostVnd"] for day in days for item in day["activities"]]
    total = sum(cost for cost in costs if cost is not None)
    if total > MAX_VND:
        raise serializers.ValidationError(
            {"estimatedGroupCostVnd": "Tổng chi phí vượt miền số nguyên VND hỗ trợ."}
        )
    return total, None in costs


def itinerary_data(row, *, history=False):
    work = not history and row.pending_days is not None
    days = row.pending_days if work else row.days
    total, unknown = totals(days)
    data = criteria(row.request)
    data.pop("notes")
    # History can be read before the first locked access materializes an expired working copy.
    expired_work = history and row.pending_days is not None and row.expires_at <= timezone.now()
    return {
        **data,
        "id": str(row.pk),
        "ownerId": str(row.request.owner_id),
        "title": row.title,
        "startDate": row.start_date.isoformat(),
        "endDate": end_date(row.start_date, row.request.days_count).isoformat(),
        "isDraft": row.is_draft,
        "draftExpiresAt": timestamp(row.expires_at) if not history else None,
        "hasUnsavedChanges": work,
        "pendingDraftDays": row.pending_days if work else None,
        "days": days,
        "version": row.version + int(expired_work),
        "totalEstimatedCostVnd": total,
        "hasUnknownCostItems": unknown,
        "createdAt": timestamp(row.created_at),
        "updatedAt": timestamp(row.updated_at),
    }
