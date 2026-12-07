from datetime import timedelta

from django.db import transaction
from django.db.models import Avg, Count, Exists, F, OuterRef, Q, Value
from django.shortcuts import get_object_or_404
from django.utils import timezone

from accounts.errors import Problem
from catalog.models import Destination
from catalog.serializers import destination_data
from staff.audit import record_event
from staff.queries import page
from staff.serializers import timestamp

from .models import Favorite, Review
from .serializers import review_data


def with_feedback(rows, user=None):
    public = Q(reviews__status="PUBLISHED", status="ACTIVE", category__status="ACTIVE")
    mine = (
        Exists(Favorite.objects.filter(destination_id=OuterRef("pk"), owner=user))
        if user and user.is_authenticated
        else Value(False)
    )
    return rows.annotate(
        avg_rating=Avg("reviews__rating", filter=public),
        published_count=Count("reviews", filter=public),
        is_favorite=mine,
    )


def reviews():
    return Review.objects.select_related("owner", "destination__category", "moderated_by").order_by(
        "-updated_at", "id"
    )


def details(dest, user):
    rows = reviews().filter(destination=dest)
    own = rows.filter(owner=user).first() if user.is_authenticated else None
    visible = dest.status == dest.category.status == "ACTIVE"
    return {
        "publishedReviews": [review_data(r) for r in rows.filter(status="PUBLISHED")] if visible else [],
        "myReview": review_data(own, personal=True) if own else None,
        "isFavorite": dest.is_favorite,
    }


def favorites(owner):
    rows = (
        Destination.objects.select_related("category")
        .filter(favorites__owner=owner)
        .annotate(added_at=F("favorites__created_at"))
        .order_by("-added_at", "id")
    )
    result = []
    for row in with_feedback(rows, owner):
        if row.status == row.category.status == "ACTIVE":
            result.append(destination_data(row))
        else:
            # Only the owner's existing reference and the time they added it are exposed.
            result.append(
                {
                    "id": row.pk,
                    "name": "Địa điểm không còn công khai",
                    "region": "",
                    "categoryId": "",
                    "categoryName": "",
                    "address": "",
                    "description": "",
                    "imageUrl": "",
                    "openingHours": "",
                    "status": "HIDDEN",
                    "effectivelyPublic": False,
                    "estimatedCostVnd": None,
                    "averageRating": None,
                    "publishedReviewCount": 0,
                    "isFavorite": True,
                    "version": 0,
                    "updatedAt": timestamp(row.added_at),
                }
            )
    return result


def public_for_update(key):
    return get_object_or_404(
        Destination.objects.select_related("category").select_for_update(),
        pk=key,
        status="ACTIVE",
        category__status="ACTIVE",
    )


@transaction.atomic
def add_favorite(owner, key):
    dest = public_for_update(key)
    Favorite.objects.get_or_create(owner=owner, destination=dest)


@transaction.atomic
def upsert(owner, data):
    dest = public_for_update(data["destinationId"])
    fields = {
        "rating": data["rating"],
        "comment": data["comment"],
        "status": "PENDING",
        "reason": "",
        "moderated_at": None,
        "moderated_by": None,
    }
    row, created = Review.objects.select_for_update().get_or_create(
        owner=owner, destination=dest, defaults=fields
    )
    if not created:
        update_revision(row, fields)
    return review_data(row, personal=True)


def queue(query):
    rows = reviews()
    if query["status"] != "ALL":
        rows = rows.filter(status=query["status"])
    if query["destination_id"] != "ALL":
        rows = rows.filter(destination_id=query["destination_id"])
    term = query["query"]
    if term:
        rows = rows.filter(
            Q(owner__display_name__icontains=term)
            | Q(destination__name__icontains=term)
            | Q(comment__icontains=term)
            | Q(id__icontains=term)
        )
    return page(rows, query, lambda row: review_data(row, moderator=True))


def update_revision(row, fields):
    # The FE carries this timestamp verbatim. Even writes within a single clock tick must differ.
    stamp = max(timezone.now(), row.updated_at + timedelta(microseconds=1))
    Review.objects.filter(pk=row.pk).update(updated_at=stamp, **fields)
    row.refresh_from_db()


@transaction.atomic
def moderate(actor, key, data):
    row = get_object_or_404(reviews().select_for_update(of=("self",)), pk=key)
    if row.updated_at != data["expectedUpdatedAt"]:
        raise Problem(409, "CONFLICT", "Đánh giá đã thay đổi. Vui lòng mở lại nội dung trước khi duyệt.")
    previous = row.status
    update_revision(
        row,
        {
            "status": data["status"],
            "reason": data["reason"],
            "moderated_by": actor,
            "moderated_at": timezone.now(),
        },
    )
    record_event(
        actor,
        "REVIEW",
        row.pk,
        row.destination.name,
        "REVIEW_MODERATED",
        "Kiểm duyệt đánh giá",
        row.reason,
        {"Trạng thái": previous},
        {"Trạng thái": row.status},
    )
    return review_data(row, moderator=True)
