import uuid

from django.conf import settings
from django.db import models
from django.db.models import Q

from catalog.models import MAX_VND, Category, Destination

PACES = ("SLOW", "MODERATE", "FAST")


class TripRequest(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    region = models.CharField(max_length=100)
    start_date = models.DateField()
    days_count = models.PositiveSmallIntegerField()
    party_size = models.PositiveSmallIntegerField()
    budget_vnd = models.PositiveBigIntegerField()
    categories = models.ManyToManyField(Category)
    pace = models.CharField(max_length=8)
    notes = models.CharField(max_length=2000, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=Q(days_count__range=(1, 14)), name="trip_days_range"),
            models.CheckConstraint(condition=Q(party_size__range=(1, 50)), name="trip_party_range"),
            models.CheckConstraint(
                condition=Q(pace__in=PACES, budget_vnd__lte=MAX_VND), name="trip_budget_pace"
            ),
        ]


class Itinerary(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    request = models.ForeignKey(TripRequest, on_delete=models.PROTECT)
    title = models.CharField(max_length=150)
    start_date = models.DateField()
    is_draft = models.BooleanField(default=True)
    expires_at = models.DateTimeField(null=True)
    days = models.JSONField()
    pending_days = models.JSONField(null=True)
    version = models.PositiveBigIntegerField(default=1)
    generation_key = models.CharField(max_length=64, blank=True)
    deleted_at = models.DateTimeField(null=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        indexes = [
            models.Index(fields=["request", "generation_key"]),
            models.Index(fields=["is_draft", "-updated_at"]),
        ]
        constraints = [
            models.CheckConstraint(condition=Q(version__gte=1), name="plan_positive_version"),
            models.CheckConstraint(
                condition=Q(is_draft=True, expires_at__isnull=False, pending_days__isnull=True)
                | Q(is_draft=False, expires_at__isnull=True, pending_days__isnull=True)
                | Q(is_draft=False, expires_at__isnull=False, pending_days__isnull=False),
                name="plan_working_state",
            ),
        ]


class DestinationReference(models.Model):
    # Preserve catalog references even when an activity is removed or its destination is hidden.
    itinerary = models.ForeignKey(Itinerary, on_delete=models.PROTECT)
    destination = models.ForeignKey(Destination, on_delete=models.PROTECT)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["itinerary", "destination"], name="plan_catalog_ref")]


class DayPreview(models.Model):
    prompt_hash = models.CharField(max_length=64, blank=True)
    itinerary = models.ForeignKey(Itinerary, on_delete=models.CASCADE)
    day_number = models.PositiveSmallIntegerField()
    version = models.PositiveBigIntegerField()
    activities = models.JSONField()

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["itinerary", "day_number"], name="one_current_day_preview")
        ]

class AIInvocation(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    operation = models.CharField(max_length=16)
    started_at = models.DateTimeField(auto_now_add=True)
    deadline = models.DateTimeField()
    outcome = models.CharField(max_length=20, default="RUNNING")

    class Meta:
        indexes = [models.Index(fields=["owner", "started_at"])]


class Conversation(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    itinerary = models.ForeignKey(Itinerary, null=True, on_delete=models.PROTECT)
    title = models.CharField(max_length=150, default="Hội thoại mới")
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["owner", "itinerary"], name="chat_per_itinerary")]


class ChatTurn(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    conversation = models.ForeignKey(Conversation, related_name="turns", on_delete=models.CASCADE)
    client_id = models.UUIDField()
    question = models.CharField(max_length=2000)
    answer = models.TextField(blank=True)
    answer_id = models.UUIDField(default=uuid.uuid4)
    answered_at = models.DateTimeField(null=True)
    created_at = models.DateTimeField(auto_now_add=True)
    error = models.CharField(max_length=300, blank=True)
    invocation = models.ForeignKey(AIInvocation, on_delete=models.PROTECT)

    class Meta:
        ordering = ["created_at", "pk"]
        constraints = [models.UniqueConstraint(fields=["conversation", "client_id"], name="chat_send_once")]
