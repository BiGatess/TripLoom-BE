import uuid

from django.contrib.postgres.fields import ArrayField
from django.db import models
from django.db.models import Q
from django.db.models.functions import Lower
from django.db.models.expressions import RawSQL

STATUSES = ("ACTIVE", "HIDDEN")
MAX_VND = 9007199254740991


def category_id():
    return "CAT" + uuid.uuid4().hex


def destination_id():
    return "DN" + uuid.uuid4().hex


def service_id():
    return "SV" + uuid.uuid4().hex


class City(models.Model):
    name = models.CharField(primary_key=True, max_length=100)

    class Meta:
        constraints = [models.UniqueConstraint(Lower("name"), name="catalog_city_name_ci")]


class Category(models.Model):
    id = models.CharField(primary_key=True, max_length=40, default=category_id, editable=False)
    name = models.CharField(max_length=80)
    city = models.ForeignKey(City, null=True, on_delete=models.PROTECT, related_name="categories")
    code_number = models.PositiveBigIntegerField(unique=True, editable=False,
        db_default=RawSQL("nextval('catalog_category_code_seq')", ()))
    slug = models.SlugField(max_length=120, unique=True)
    description = models.CharField(max_length=400)
    status = models.CharField(max_length=6, default="ACTIVE")
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(Lower("name"), "city", name="catalog_city_category_name_ci"),
            models.CheckConstraint(condition=Q(status__in=STATUSES), name="catalog_category_status"),
        ]


class Listing(models.Model):
    name = models.CharField(max_length=150)
    description = models.TextField()
    image_url = models.TextField(blank=True)
    gallery_urls = ArrayField(models.TextField(), default=list, blank=True)
    status = models.CharField(max_length=6, default="ACTIVE")
    version = models.PositiveBigIntegerField(default=1)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True
        constraints = [
            models.CheckConstraint(condition=Q(status__in=STATUSES), name="%(class)s_valid_status"),
            models.CheckConstraint(condition=Q(version__gte=1), name="%(class)s_version_positive"),
            models.CheckConstraint(condition=Q(gallery_urls__len__lte=4), name="%(class)s_gallery_limit"),
        ]


class Destination(Listing):
    id = models.CharField(primary_key=True, max_length=40, default=destination_id, editable=False)
    category = models.ForeignKey(Category, on_delete=models.PROTECT, related_name="destinations")
    region = models.CharField(max_length=100)
    region_slug = models.SlugField(max_length=110, db_index=True)
    address = models.CharField(max_length=500)
    estimated_cost_vnd = models.PositiveBigIntegerField(null=True)
    opening_hours = models.CharField(max_length=200, blank=True)

    class Meta(Listing.Meta):
        constraints = Listing.Meta.constraints + [
            models.CheckConstraint(condition=Q(estimated_cost_vnd__lte=MAX_VND), name="dest_cost_js_safe"),
        ]
        indexes = [models.Index(fields=["status", "name", "id"], name="dest_status_order")]


class TravelService(Listing):
    id = models.CharField(primary_key=True, max_length=40, default=service_id, editable=False)
    destination = models.ForeignKey(Destination, on_delete=models.PROTECT, related_name="services")
    service_type = models.CharField(max_length=120)
    price_per_guest_vnd = models.PositiveBigIntegerField()
    max_daily_capacity = models.PositiveIntegerField()

    class Meta(Listing.Meta):
        constraints = Listing.Meta.constraints + [
            models.CheckConstraint(condition=Q(price_per_guest_vnd__lte=MAX_VND), name="svc_price_js_safe"),
            models.CheckConstraint(condition=Q(max_daily_capacity__gte=1), name="svc_positive_capacity"),
        ]
        indexes = [models.Index(fields=["status", "name", "id"], name="svc_status_order")]


class ServiceReservation(models.Model):
    """Capacity consumed by one booking, including holds recorded before booking details existed."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    service = models.ForeignKey(TravelService, on_delete=models.PROTECT, related_name="reservations")
    service_date = models.DateField()
    guest_count = models.PositiveIntegerField()
    status = models.CharField(max_length=16)
    expires_at = models.DateTimeField(null=True)

    class Meta:
        indexes = [models.Index(fields=["service", "service_date", "status"], name="capacity_service_day"),
                   models.Index(fields=["expires_at"], condition=Q(status="PENDING_PAYMENT"), name="capacity_due_holds")]
        constraints = [
            models.CheckConstraint(condition=Q(guest_count__gte=1), name="capacity_positive_guests"),
            models.CheckConstraint(condition=Q(status__in=["CONFIRMED", "CANCELLED", "EXPIRED"]) |
                                   Q(status="PENDING_PAYMENT", expires_at__isnull=False), name="capacity_valid_state"),
        ]
