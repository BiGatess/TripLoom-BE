from rest_framework import serializers

from accounts.serializers import InputSerializer
from staff.serializers import PageQuery, timestamp
from .images import validate_image
from .models import MAX_VND, STATUSES


class CityInput(InputSerializer):
    name = serializers.CharField(min_length=2, max_length=100)


class CategoryInput(InputSerializer):
    city = serializers.CharField(min_length=2, max_length=100)
    name = serializers.CharField(min_length=2, max_length=80)
    description = serializers.CharField(min_length=5, max_length=400)
    status = serializers.ChoiceField(choices=STATUSES)


class ListingInput(InputSerializer):
    name = serializers.CharField(min_length=2, max_length=150)
    description = serializers.CharField(min_length=10, max_length=20000)
    imageUrl = serializers.CharField(source="image_url", allow_blank=True, validators=[validate_image])
    galleryUrls = serializers.ListField(source="gallery_urls", required=False, max_length=4,
                                       child=serializers.CharField(validators=[validate_image]))
    status = serializers.ChoiceField(choices=STATUSES)
    expectedVersion = serializers.IntegerField(min_value=1, required=False)


class DestinationInput(ListingInput):
    categoryId = serializers.CharField(source="category_id", max_length=40)
    region = serializers.CharField(max_length=100)
    address = serializers.CharField(min_length=5, max_length=500)
    estimatedCostVnd = serializers.IntegerField(source="estimated_cost_vnd", allow_null=True, min_value=0, max_value=MAX_VND)
    openingHours = serializers.CharField(source="opening_hours", allow_blank=True, max_length=200)


class ServiceInput(ListingInput):
    name = serializers.CharField(min_length=3, max_length=150)
    destinationId = serializers.CharField(source="destination_id", max_length=40)
    serviceType = serializers.CharField(source="service_type", allow_blank=True, max_length=120)
    pricePerGuestVnd = serializers.IntegerField(source="price_per_guest_vnd", min_value=0, max_value=MAX_VND)
    maxDailyCapacity = serializers.IntegerField(source="max_daily_capacity", min_value=1, max_value=2147483647)


class StatusInput(InputSerializer):
    status = serializers.ChoiceField(choices=STATUSES)
    expectedVersion = serializers.IntegerField(min_value=1, required=False)


class HiddenQuery(InputSerializer):
    include_hidden = serializers.BooleanField(default=False)


class CategoryQuery(PageQuery, HiddenQuery):
    city = serializers.CharField(max_length=100, required=False)
    page_size = serializers.IntegerField(min_value=1, max_value=100, default=20)


class ListingQuery(PageQuery, HiddenQuery):
    status = serializers.ChoiceField(choices=(*STATUSES, "ALL"), default="ALL")


class DestinationQuery(ListingQuery):
    region = serializers.CharField(max_length=110, default="ALL")
    category_id = serializers.CharField(max_length=120, default="ALL")


class ServiceQuery(ListingQuery):
    destination_id = serializers.CharField(max_length=40, default="ALL")


class DateQuery(InputSerializer):
    service_date = serializers.DateField(input_formats=["%Y-%m-%d"])


def category_data(row):
    return {"id": row.pk, "code": f"CAT-{row.code_number:04d}", "city": row.city_id,
            "slug": row.slug, "name": row.name, "description": row.description,
            "status": row.status, "destinationCount": row.destination_count, "updatedAt": timestamp(row.updated_at)}


def listing_data(row, detail):
    data = {"id": row.pk, "name": row.name, "description": row.description, "imageUrl": row.image_url,
            "status": row.status, "version": row.version, "updatedAt": timestamp(row.updated_at)}
    if detail:
        data["galleryUrls"] = row.gallery_urls
    return data


def destination_data(row, detail=False):
    category = row.category
    return {**listing_data(row, detail), "region": row.region, "address": row.address,
            "categoryId": category.pk, "categoryName": category.name, "categoryHidden": category.status != "ACTIVE",
            "estimatedCostVnd": row.estimated_cost_vnd, "openingHours": row.opening_hours,
            "effectivelyPublic": row.status == category.status == "ACTIVE",
            "averageRating": round(row.avg_rating, 1) if getattr(row, "avg_rating", None) is not None else None,
            "publishedReviewCount": getattr(row, "published_count", 0), "isFavorite": getattr(row, "is_favorite", False)}


def service_data(row, detail=False):
    dest = row.destination
    return {**listing_data(row, detail), "destinationId": dest.pk, "destinationName": dest.name,
            "destinationHidden": dest.status != "ACTIVE", "categoryHidden": dest.category.status != "ACTIVE",
            "effectivelyBookable": row.status == dest.status == dest.category.status == "ACTIVE",
            "serviceType": row.service_type, "pricePerGuestVnd": row.price_per_guest_vnd,
            "maxDailyCapacity": row.max_daily_capacity}
