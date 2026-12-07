from django.db import transaction
from django.shortcuts import get_object_or_404
from rest_framework.exceptions import ValidationError

from catalog.models import MAX_VND, Category
from catalog.queries import destinations, slug
from catalog.serializers import destination_data
from feedback.services import with_feedback

from .models import TripRequest
from .serializers import criteria, end_date


@transaction.atomic
def create(owner, data):
    data = data.copy()
    end_date(data["start_date"], data["days_count"])
    data.pop("budgetScopeNote", None)
    chosen = set(data.pop("categoryIds"))
    cats = list(Category.objects.select_for_update().filter(pk__in=chosen, status="ACTIVE").order_by("pk"))
    if len(cats) != len(chosen):
        raise ValidationError({"categoryIds": "Chỉ chọn danh mục đang công khai."})
    row = TripRequest.objects.create(owner=owner, **data)
    row.categories.set(cats)
    return criteria(row)


def owned(owner, key):
    return get_object_or_404(TripRequest.objects.prefetch_related("categories"), pk=key, owner=owner)


def candidates(req):
    regions = ["Đà Nẵng", "Hội An"] if req.region in ("Đà Nẵng", "Hội An") else [req.region]
    return destinations(False).filter(region_slug__in=[slug(r) for r in regions]).order_by("name", "pk")


def group_cost(dest, req):
    cost = None if dest.estimated_cost_vnd is None else dest.estimated_cost_vnd * req.party_size
    if cost is not None and cost > MAX_VND:
        raise ValidationError({"partySize": "Chi phí toàn đoàn vượt phạm vi VND hỗ trợ."})
    return cost


def rank(req, dest, preferred):
    local = dest.region_slug == slug(req.region)
    score = 3 if local else 1
    reasons = [f"Thuộc khu vực {req.region}" if local else f"Gần khu vực {req.region}"]
    if dest.category_id in preferred:
        score += 4
        reasons.append(f"Khớp sở thích {dest.category.name}")
    cost = group_cost(dest, req)
    if cost is None:
        reasons.append("Chi phí hiện chưa có thông tin")
    elif cost * 5 <= req.budget_vnd * 2:
        score += 2
        reasons.append("Miễn phí" if cost == 0 else "Phù hợp ngân sách hoạt động toàn đoàn")
    if req.pace == "SLOW" and dest.category.slug in (
        "bien",
        "van-hoa",
        "bien-nghi-duong",
        "pho-co-van-hoa",
    ):
        score += 1
        reasons.append("Phù hợp nhịp độ thư thả")
    return score, reasons, cost


def recommend(req, owner):
    preferred = set(category.pk for category in req.categories.all())
    scored = []
    for dest in with_feedback(candidates(req), owner):
        score, reasons, cost = rank(req, dest, preferred)
        scored.append(
            (
                score,
                {
                    "destination": destination_data(dest),
                    "matchReasons": reasons[:3],
                    "estimatedGroupCostVnd": cost,
                },
            )
        )
    return {
        "request": criteria(req),
        "recommendations": [item for _, item in sorted(scored, key=lambda pair: -pair[0])],
    }
