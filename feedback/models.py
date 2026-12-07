import uuid

from django.conf import settings
from django.db import models
from django.db.models import Q

from catalog.models import Destination

STATUSES = ("PENDING", "PUBLISHED", "HIDDEN")


class Favorite(models.Model):
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    destination = models.ForeignKey(Destination, on_delete=models.PROTECT, related_name="favorites")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["owner", "destination"], name="favorite_owner_destination")
        ]


class Review(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    destination = models.ForeignKey(Destination, on_delete=models.PROTECT, related_name="reviews")
    rating = models.PositiveSmallIntegerField()
    comment = models.CharField(max_length=2000)
    status = models.CharField(max_length=9, default="PENDING")
    moderated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, on_delete=models.PROTECT, related_name="+"
    )
    moderated_at = models.DateTimeField(null=True)
    reason = models.CharField(max_length=500, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["owner", "destination"], name="review_owner_destination"),
            models.CheckConstraint(condition=Q(rating__range=(1, 5)), name="review_rating_range"),
            models.CheckConstraint(
                condition=Q(status="PENDING", moderated_by=None, moderated_at=None, reason="")
                | (
                    Q(
                        status__in=["PUBLISHED", "HIDDEN"],
                        moderated_by__isnull=False,
                        moderated_at__isnull=False,
                    )
                    & ~Q(reason="")
                ),
                name="review_decision_fields",
            ),
        ]
        indexes = [
            models.Index(fields=["status", "-updated_at"]),
            models.Index(fields=["destination", "status"]),
        ]
