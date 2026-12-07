import re

from django.db.models import Case, Exists, IntegerField, OuterRef, Q, Value, When
from catalog.queries import destinations, services
from . import itineraries
from .recommendations import candidates, rank


def safe_text(text, limit):
    value = re.sub(r"(?i)[\w.+-]+@[\w.-]+\.[a-z]{2,}|\b(?:AIza|sk-)[\w-]{12,}", "[đã ẩn]", str(text))
    value = re.sub(r"(?i)\b(otp|password|mật khẩu|api[_ ]?key)\s*[:=]?\s*\S+", "[đã ẩn]", value)
    value = re.sub(r"(?<!\w)(?:\+84|0)(?:[ .-]?\d){9,10}(?!\w)", "[đã ẩn]", value)
    return value[:limit]


def ranked(req, rows):
    preferred = set(req.categories.values_list("pk", flat=True))
    return sorted(rows, key=lambda d: -rank(req, d, preferred)[0])


def catalog_context(places):
    fields = {d.pk: {"id": d.pk, "name": safe_text(d.name,150), "region": d.region,
                     "category": d.category.name, "openingHours": safe_text(d.opening_hours,160),
                     "estimatedCostVnd": d.estimated_cost_vnd, "services": []} for d in places}
    for item in services(False).filter(destination_id__in=fields).order_by("destination_id","pk").values(
            "destination_id", "name", "price_per_guest_vnd", "id"):
        bucket = fields[item["destination_id"]]["services"]
        if len(bucket) < 3:
            bucket.append({"id": item["id"], "name": safe_text(item["name"],120), "pricePerGuestVnd": item["price_per_guest_vnd"]})
    return list(fields.values())


def plan_criteria(data):
    keep = ("region","startDate","endDate","daysCount","partySize","budgetVnd","budgetScopeNote","pace")
    return {**{key: data[key] for key in keep},
            **{k: data[k] for k in ("remainingBudgetVnd", "otherVisits") if k in data}, "preferences": data.get("preferences", []),
            "notes": safe_text(data.get("notes",""),2000)}


def day_context(day):
    return {"date": day["date"], "dayNumber": day["dayNumber"],
            "activities": [{k: a.get(k) for k in ("type","destinationId","startTime","endTime","estimatedGroupCostVnd")}
                           | {"title": safe_text(a["title"],140), "destinationName": safe_text(a.get("destinationName") or "",150)} for a in day["activities"][:30]]}


def chat_context(turn, row):
    history = list(turn.conversation.turns.filter(created_at__lt=turn.created_at, answered_at__isnull=False)
                   .order_by("-created_at")[:6])
    payload = {"history": [{"question": safe_text(t.question,600), "answer": safe_text(t.answer,1000)}
                           for t in reversed(history)], "question": safe_text(turn.question,2000)}
    terms = re.findall(r"[^\W\d_]{3,}", turn.question.lower())
    rows = destinations(False)
    if row:
        days = itineraries.working(row)
        requested = re.search(r"(?i)ngày\s+(\d{1,2})", turn.question)
        selected = [d for d in days if not requested or d["dayNumber"] == int(requested[1])]
        payload["trip"] = {"region": row.request.region, "pace": row.request.pace, "partySize": row.request.party_size,
                           "budgetVnd": row.request.budget_vnd, "daysCount": len(days), "days": [day_context(d) for d in selected]}
        rows = candidates(row.request)
    match = Q(pk__in=[])
    service_match = Q(pk__in=[])
    for term in terms[:20]:
        service_match |= Q(name__icontains=term)
        match |= Q(name__icontains=term) | Q(region__icontains=term) | Q(category__name__icontains=term)
    related = services(False).filter(destination_id=OuterRef("pk")).filter(service_match)
    rows = rows.annotate(relevance=Case(When(match | Exists(related), then=Value(1)),default=Value(0),output_field=IntegerField()))
    payload["catalog"] = catalog_context(list(rows.order_by("-relevance","name","pk")[:12]))
    return payload
