from uuid import UUID

from django.core.paginator import Paginator
from django.db.models import Q

from accounts.errors import Problem
from .models import AuditEntry, StaffRecord
from .serializers import audit_data, staff_data


def records():
    return StaffRecord.objects.filter(user__role="STAFF").select_related("user", "created_by")


def get_record(key, *, lock=False):
    rows = records()
    if lock:
        rows = rows.select_for_update(of=("self", "user"))
    try:
        lookup = Q(user_id=UUID(str(key)))
    except ValueError:
        lookup = Q(code=str(key).upper())
    record = rows.filter(lookup).first()
    if record is None:
        raise Problem(404, "NOT_FOUND", "Không tìm thấy nhân viên.")
    return record


def page(rows, query, serialize):
    paginator = Paginator(rows, query["page_size"])
    result = paginator.get_page(query["page"])
    return {"items": [serialize(row) for row in result], "page": result.number,
            "pageSize": paginator.per_page, "total": paginator.count, "totalPages": paginator.num_pages}


def list_staff(query):
    rows = records().order_by("-created_at", "user_id")
    term = query["query"]
    if term:
        rows = rows.filter(Q(code__icontains=term) | Q(user__full_name__icontains=term) | Q(user__email__icontains=term))
    if query["status"] != "ALL":
        rows = rows.filter(user__status=query["status"])
    if query["permission"] != "ALL":
        rows = rows.filter(user__permissions__contains=[query["permission"]])
    return page(rows, query, staff_data)


def list_audit(query):
    rows = AuditEntry.objects.order_by("-timestamp", "-id")
    term = query["query"]
    if term:
        rows = rows.filter(Q(actor_name__icontains=term) | Q(target_label__icontains=term)
                           | Q(action_label__icontains=term) | Q(reason__icontains=term))
    if "target_id" in query:
        target = query["target_id"]
        rows = rows.filter(Q(target_id=target) | Q(target_label__icontains=target))
    if query["target_type"] != "ALL":
        rows = rows.filter(target_type=query["target_type"])
    if "from_date" in query:
        rows = rows.filter(timestamp__date__gte=query["from_date"])
    if "to_date" in query:
        rows = rows.filter(timestamp__date__lte=query["to_date"])
    return page(rows, query, audit_data)
