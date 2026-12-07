from django.conf import settings
from django.contrib.auth import logout
from django.middleware.csrf import get_token
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from staff.services import resend_activation

from . import otp, serializers as s, services


def inputs(serializer, data):
    form = serializer(data=data)
    form.is_valid(raise_exception=True)
    return form.validated_data


@api_view(["GET"])
@permission_classes([AllowAny])
def session(request):
    get_token(request)
    user = request.user
    return Response({"authenticated": user.is_authenticated, "user": s.profile_data(user) if user.is_authenticated else None})


@api_view(["POST"])
@permission_classes([AllowAny])
def login_view(request):
    user = services.sign_in(request, **inputs(s.LoginInput, request.data))
    return Response({"authenticated": True, "user": s.profile_data(user)})


@api_view(["POST"])
def logout_view(request):
    logout(request)
    return Response(status=204)


@api_view(["POST"])
@permission_classes([AllowAny])
def register(request):
    data = inputs(s.RegisterInput, request.data)
    return Response(otp.issue(data["email"], "REGISTER", data, registration_key=request.COOKIES.get(settings.CSRF_COOKIE_NAME)))


@api_view(["POST"])
@permission_classes([AllowAny])
def verify_register(request):
    data = inputs(s.VerifyInput, request.data)
    otp.consume(data["email"], "REGISTER", data["code"], registration_key=request.COOKIES.get(settings.CSRF_COOKIE_NAME))
    return Response({"email": data["email"], "message": "Đã tạo tài khoản. Vui lòng đăng nhập."}, status=201)


@api_view(["POST"])
@permission_classes([AllowAny])
def request_reset(request):
    data = inputs(s.EmailInput, request.data)
    return Response(otp.issue(data["email"], "PASSWORD_RESET"))


@api_view(["POST"])
@permission_classes([AllowAny])
def confirm_reset(request):
    data = inputs(s.ResetInput, request.data)
    otp.consume(data["email"], "PASSWORD_RESET", data["code"], data["newPassword"])
    return Response({"message": "Đã đổi mật khẩu. Vui lòng đăng nhập lại."})


@api_view(["POST"])
@permission_classes([AllowAny])
def resend(request):
    data = inputs(s.OtpInput, request.data)
    if data["purpose"] == "STAFF_ACTIVATION":
        actor = request.user if request.user.is_authenticated else None
        _, state = resend_activation(data["email"], actor)
        return Response(state)
    return Response(otp.issue(**data))


@api_view(["GET"])
@permission_classes([AllowAny])
def otp_state(request):
    return Response(otp.read_state(**inputs(s.OtpInput, request.query_params)))


@api_view(["POST"])
def change_password(request):
    services.change_password(request, **inputs(s.ChangePasswordInput, request.data))
    return Response({"message": "Đã cập nhật mật khẩu. Các phiên đăng nhập khác đã hết hiệu lực."})


@api_view(["GET", "PUT"])
def profile(request):
    user = request.user
    if request.method == "PUT":
        user = services.update_profile(request, inputs(s.ProfileInput, request.data))
    return Response(s.profile_data(user))
