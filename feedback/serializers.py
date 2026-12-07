from rest_framework import serializers

from accounts.serializers import InputSerializer
from staff.serializers import PageQuery, timestamp

from .models import STATUSES


class ReviewInput(InputSerializer):
    destinationId = serializers.CharField(max_length=40)
    rating = serializers.IntegerField(min_value=1, max_value=5)
    comment = serializers.CharField(min_length=10, max_length=2000)


class Decision(InputSerializer):
    status = serializers.ChoiceField(choices=("PUBLISHED", "HIDDEN"))
    reason = serializers.CharField(min_length=5, max_length=500)
    expectedUpdatedAt = serializers.DateTimeField()


class ReviewQuery(PageQuery):
    destination_id = serializers.CharField(max_length=40, default="ALL")
    status = serializers.ChoiceField(choices=(*STATUSES, "ALL"), default="ALL")


def review_data(row, *, personal=False, moderator=False):
    visible = row.destination.status == row.destination.category.status == "ACTIVE"
    data = {
        "id": str(row.pk),
        "destinationId": row.destination_id,
        "destinationName": row.destination.name if visible or moderator else "Địa điểm không còn công khai",
        "destinationPublic": visible,
        "userId": str(row.owner_id),
        "userName": row.owner.display_name,
        "rating": row.rating,
        "comment": row.comment,
        "status": row.status,
        "createdAt": timestamp(row.created_at),
        "updatedAt": timestamp(row.updated_at),
    }
    if row.moderated_at and (personal or moderator):
        data.update(moderationReason=row.reason, moderatedAt=timestamp(row.moderated_at))
        if moderator:
            data["moderatedBy"] = row.moderated_by.full_name
    return data
