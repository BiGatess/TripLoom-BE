from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

from accounts.access import AdminOnly
from accounts.serializers import InputSerializer
from accounts.views import inputs
from . import queries, serializers as s, services


@api_view(["GET", "POST"])
@permission_classes([AdminOnly])
def collection(request):
    if request.method == "GET":
        return Response(queries.list_staff(inputs(s.StaffQuery, request.query_params)))
    record, state = services.invite(request.user, inputs(s.CreateStaff, request.data))
    return Response({"staff": s.staff_data(record), "otpState": state}, status=201)


@api_view(["GET", "PUT"])
@permission_classes([AdminOnly])
def detail(request, key):
    if request.method == "GET":
        record = queries.get_record(key)
    else:
        record = services.edit(request.user, key, inputs(s.UpdateStaff, request.data))
    return Response(s.staff_data(record))


@api_view(["PUT"])
@permission_classes([AdminOnly])
def permissions(request, key):
    return Response(s.staff_data(services.set_permissions(request.user, key, inputs(s.PermissionsChange, request.data))))


@api_view(["POST"])
@permission_classes([AdminOnly])
def lock_state(request, key):
    return Response(s.staff_data(services.set_lock(request.user, key, inputs(s.LockChange, request.data))))


@api_view(["POST"])
@permission_classes([AdminOnly])
def resend(request, key):
    inputs(InputSerializer, request.data)
    record, state = services.resend_activation(queries.get_record(key).user.email, request.user)
    return Response({"staff": s.staff_data(record), "otpState": state})


@api_view(["POST"])
@permission_classes([AllowAny])
def activate(request):
    services.activate(inputs(s.Activation, request.data))
    return Response({"message": "Đã kích hoạt tài khoản. Vui lòng đăng nhập cổng quản trị."})


@api_view(["GET"])
@permission_classes([AdminOnly])
def audit_log(request):
    return Response(queries.list_audit(inputs(s.AuditQuery, request.query_params)))
