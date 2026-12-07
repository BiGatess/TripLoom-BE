from uuid import NAMESPACE_URL, uuid4, uuid5

from django.db import IntegrityError, transaction
from django.db.models import Sum
from django.shortcuts import get_object_or_404
from django.utils import timezone

from accounts.access import can_manage_module, may_enter_backoffice
from accounts.errors import Problem
from staff.audit import record_event
from .models import Category, City, Destination, TravelService
from .queries import categories, occupied, slug

LABEL = {Category: "danh mục", Destination: "địa điểm", TravelService: "dịch vụ"}


def snapshot(row):
    data = {"Tên": row.name, "Trạng thái": row.status}
    if isinstance(row, Category):
        data["Thành phố"] = row.city_id or "Chưa gán thành phố"
    elif isinstance(row, Destination):
        data.update({"Danh mục": row.category_id, "Tỉnh thành": row.region, "Giá tham khảo": "Chưa có thông tin" if row.estimated_cost_vnd is None else f"{row.estimated_cost_vnd:,} VND"})
    elif isinstance(row, TravelService):
        data.update({"Địa điểm": row.destination_id, "Giá mỗi khách": f"{row.price_per_guest_vnd:,} VND",
                     "Sức chứa": str(row.max_daily_capacity)})
    if hasattr(row, "version"):
        data["Phiên bản"] = str(row.version)
    return data


def log(actor, row, action, before):
    label = {"CREATE": "Tạo", "UPDATE": "Cập nhật", "STATUS": "Đổi trạng thái"}[action]
    record_event(actor, "CATALOG", row.pk, row.name, "CATALOG_" + action, f"{label} {LABEL[type(row)]}",
                 before=before, after=snapshot(row))


@transaction.atomic
def create_city(actor, name, *, reuse=False):
    if not may_enter_backoffice(actor) or actor.role != "ADMIN":
        raise Problem(403, "FORBIDDEN", "Chỉ Admin được thêm thành phố.")
    name = " ".join(name.split())
    city, created = City.objects.get_or_create(name__iexact=name, defaults={"name": name})
    if not created:
        if reuse:
            return city
        raise Problem(409, "CONFLICT", "Thành phố đã tồn tại.")
    audit_id = uuid5(NAMESPACE_URL, "triploom:catalog:city:" + city.name)
    record_event(actor, "CATALOG", audit_id, city.name, "CITY_CREATED", "Thêm thành phố", after={"Tên": city.name})
    return city


@transaction.atomic
def save_category(actor, data, key=None):
    if not may_enter_backoffice(actor) or actor.role != "ADMIN":
        raise Problem(403, "FORBIDDEN", "Chỉ Admin được quản lý danh mục.")
    row = get_object_or_404(Category.objects.select_for_update(), pk=key) if key else Category()
    before = snapshot(row) if key else {}
    city = create_city(actor, data["city"], reuse=True)
    if key and row.city_id != city.pk and row.destinations.exclude(region=city.name).exists():
        raise Problem(409, "CONFLICT", "Danh mục còn địa điểm thuộc thành phố khác.")
    row.city = city
    for name in ("name", "description", "status"):
        setattr(row, name, data[name])
    if not key:
        row.slug = slug(row.name) or "danh-muc"
    for attempt in range(2):
        try:
            with transaction.atomic():
                row.save()
            break
        except IntegrityError as exc:
            constraint = exc.__cause__.diag.constraint_name
            if constraint == "catalog_city_category_name_ci":
                raise Problem(409, "CONFLICT", "Tên danh mục đã tồn tại.", {"name": "Vui lòng dùng tên khác."}) from exc
            if key or attempt or constraint != "catalog_category_slug_key":
                raise
            row.slug += "-" + uuid4().hex
    log(actor, row, "UPDATE" if key else "CREATE", before)
    return categories(True).get(pk=row.pk)


def require_version(row, expected, required):
    if required and expected is None:
        raise Problem(400, "VALIDATION_ERROR", "Thiếu phiên bản khi cập nhật.", {"expectedVersion": "Trường bắt buộc."})
    if expected is not None and expected != row.version:
        raise Problem(409, "CONFLICT", "Dữ liệu đã thay đổi. Vui lòng tải lại trước khi lưu.")


def bind_parent(row, data, creating):
    if isinstance(row, Destination):
        parent = Category.objects.select_for_update().filter(pk=data["category_id"]).first()
        if not parent or ((creating or row.category_id != parent.pk) and parent.status != "ACTIVE"):
            raise Problem(400, "VALIDATION_ERROR", "Danh mục không khả dụng.", {"categoryId": "Chọn danh mục đang hoạt động."})
        row.category = parent
        if not parent.city_id or data["region"] != parent.city_id:
            raise Problem(400, "VALIDATION_ERROR", "Danh mục không thuộc thành phố đã chọn.", {"categoryId": "Chọn danh mục của thành phố này."})
        row.region_slug = slug(parent.city_id)
    else:
        parent = Destination.objects.select_for_update().filter(pk=data["destination_id"]).first()
        if parent:
            parent.category = Category.objects.select_for_update().get(pk=parent.category_id)
        if not parent or ((creating or row.destination_id != parent.pk) and not parent.status == parent.category.status == "ACTIVE"):
            raise Problem(400, "VALIDATION_ERROR", "Địa điểm không khả dụng.", {"destinationId": "Chọn địa điểm công khai."})
        row.destination = parent
        if not creating and data["max_daily_capacity"] < row.max_daily_capacity:
            days = occupied(row.pk).filter(service_date__gte=timezone.localdate()).values("service_date").annotate(total=Sum("guest_count"))
            if days.filter(total__gt=data["max_daily_capacity"]).exists():
                raise Problem(409, "CONFLICT", "Sức chứa mới thấp hơn số khách đã giữ chỗ hoặc xác nhận.")


@transaction.atomic
def save_listing(actor, model, data, key=None, *, status_only=False):
    permission = {Destination: "STAFF_DESTINATION", TravelService: "STAFF_SERVICE"}[model]
    if not can_manage_module(actor, permission):
        raise Problem(403, "FORBIDDEN", "Bạn không có quyền thay đổi dữ liệu này.")
    row = get_object_or_404(model.objects.select_for_update(), pk=key) if key else model()
    before = snapshot(row) if key else {}
    if key:
        require_version(row, data.get("expectedVersion"), required=not status_only)
    elif "expectedVersion" in data:
        raise Problem(400, "VALIDATION_ERROR", "Phiên bản chỉ dùng khi cập nhật.")
    if not status_only:
        bind_parent(row, data, not key)
        fields = ["name", "description", "image_url", "gallery_urls"]
        if model == Destination:
            fields += ["region", "address", "estimated_cost_vnd", "opening_hours"]
        else:
            fields += ["service_type", "price_per_guest_vnd", "max_daily_capacity"]
        for field in fields:
            if field in data:
                setattr(row, field, data[field])
        if model == TravelService:
            row.image_url = row.image_url or row.destination.image_url
    row.status = data["status"]
    if key:
        row.version += 1
    row.save()
    log(actor, row, "STATUS" if status_only else ("UPDATE" if key else "CREATE"), before)
    return row
