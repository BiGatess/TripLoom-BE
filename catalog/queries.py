from django.db.models import Count, FilteredRelation, Q, Sum
from django.db.models.functions import Now
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.utils.text import slugify

from feedback.services import with_feedback
from accounts.access import can_manage_module
from accounts.errors import Problem
from staff.queries import page
from .models import Category, Destination, ServiceReservation, TravelService
from .serializers import category_data, destination_data, service_data


def slug(value):
    return slugify(value.lower().replace("đ", "d"))


def hidden_access(user, query, permission=None):
    if not query["include_hidden"]:
        return False
    if not user.is_authenticated:
        raise Problem(401, "UNAUTHORIZED", "Vui lòng đăng nhập.")
    if not (user.is_active and (user.role == "ADMIN" or can_manage_module(user, permission))):
        raise Problem(403, "FORBIDDEN", "Bạn không có quyền xem dữ liệu ẩn của mục này.")
    return True


def categories(hidden):
    rows = Category.objects.all()
    if hidden:
        return rows.annotate(destination_count=Count("destinations"))
    return rows.filter(status="ACTIVE", city__isnull=False).annotate(destination_count=Count("destinations", filter=Q(destinations__status="ACTIVE")))


def destinations(hidden):
    rows = Destination.objects.select_related("category")
    return rows if hidden else rows.filter(status="ACTIVE", category__status="ACTIVE")


def services(hidden):
    rows = TravelService.objects.select_related("destination__category")
    return rows if hidden else rows.filter(status="ACTIVE", destination__status="ACTIVE", destination__category__status="ACTIVE")


def list_categories(query, hidden):
    rows = categories(hidden)
    if query.get("city"):
        rows = rows.filter(city_id=query["city"])
    term = query["query"]
    if term:
        match = Q(name__icontains=term) | Q(description__icontains=term) | Q(city__name__icontains=term)
        if term.upper().startswith("CAT-") and term[4:].isascii() and term[4:].isdigit() and len(term) <= 22:
            match |= Q(code_number=int(term[4:]))
        rows = rows.filter(match | Q(id__icontains=term))
    return page(rows.order_by("name", "id"), query, category_data)


def list_destinations(query, hidden, user=None):
    rows = with_feedback(destinations(hidden), user)
    if query["status"] != "ALL":
        rows = rows.filter(status=query["status"])
    if query["region"] != "ALL":
        rows = rows.filter(Q(region__iexact=query["region"]) | Q(region_slug=slug(query["region"])))
    if query["category_id"] != "ALL":
        rows = rows.filter(Q(category_id=query["category_id"]) | Q(category__slug=query["category_id"]))
    term = query["query"]
    if term:
        rows = rows.filter(Q(name__icontains=term) | Q(description__icontains=term) | Q(region__icontains=term) | Q(id__icontains=term))
    return page(rows.defer("gallery_urls").order_by("name", "id"), query, destination_data)


def list_services(query, hidden):
    rows = services(hidden)
    if query["status"] != "ALL":
        rows = rows.filter(status=query["status"])
    if query["destination_id"] != "ALL":
        rows = rows.filter(destination_id=query["destination_id"])
    term = query["query"]
    if term:
        rows = rows.filter(Q(name__icontains=term) | Q(destination__name__icontains=term) | Q(id__icontains=term))
    return page(rows.defer("gallery_urls", "destination__gallery_urls", "destination__image_url").order_by("name", "id"), query, service_data)


def consuming_capacity(prefix=""):
    return (Q(**{prefix + "status": "CONFIRMED"})
            | Q(**{prefix + "status": "PENDING_PAYMENT", prefix + "expires_at__gt": Now()}))


def occupied(service_id):
    return ServiceReservation.objects.filter(consuming_capacity(), service_id=service_id)


def availability(key, day):
    # One PostgreSQL statement reads visibility, capacity and occupancy from the same snapshot.
    rows = services(False).select_related(None).only("id", "max_daily_capacity", "price_per_guest_vnd").annotate(
        day_holds=FilteredRelation("reservations", condition=Q(reservations__service_date=day) & consuming_capacity("reservations__"))
    ).annotate(booked=Sum("day_holds__guest_count", default=0))
    row = get_object_or_404(rows, pk=key)
    booked = row.booked
    remaining = max(0, row.max_daily_capacity - booked)
    available = day >= timezone.localdate() and remaining > 0
    return {"serviceId": row.pk, "serviceDate": day.isoformat(), "maxDailyCapacity": row.max_daily_capacity,
            "bookedGuests": booked, "remainingCapacity": remaining, "pricePerGuestVnd": row.price_per_guest_vnd,
            "available": available, "message": "" if available else "Ngày đã qua hoặc dịch vụ đã hết chỗ."}
