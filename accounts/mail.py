import logging
from concurrent.futures import ThreadPoolExecutor
from threading import BoundedSemaphore

from django.conf import settings
from django.core.mail import send_mail
from django.db import close_old_connections
from django.template.loader import render_to_string
from django.utils import timezone

from .errors import Problem
from .models import OtpChallenge

logger = logging.getLogger(__name__)
_pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="reset-mail")
_slots = BoundedSemaphore(8)

OTP_EMAILS = {
    "STAFF_ACTIVATION": {
        "title": "Kích hoạt tài khoản nhân viên",
        "code_label": "Mã xác thực của bạn",
        "header_color": "#104e49",
        "panel_color": "#e9f6f1",
        "panel_border": "#c3e3d8",
        "intro": "Quản trị viên đã mời bạn tham gia TripLoom. Hãy dùng mã dưới đây để xác nhận email và tự đặt mật khẩu cho tài khoản nhân viên.",
        "instruction": "Mở màn hình “Kích hoạt tài khoản nhân viên” trên TripLoom, nhập email nhận thư này, mã xác thực và mật khẩu bạn muốn dùng.",
        "unexpected": "Nếu bạn không biết về lời mời này, hãy bỏ qua thư hoặc liên hệ trực tiếp với người đã mời bạn.",
    },
    "REGISTER": {
        "title": "Xác nhận email đăng ký",
        "code_label": "Mã tạo tài khoản",
        "header_color": "#104e49",
        "panel_color": "#e9f6f1",
        "panel_border": "#c3e3d8",
        "intro": "Chào mừng bạn đến với TripLoom! Chỉ còn một bước để tạo tài khoản bằng địa chỉ email này.",
        "instruction": "Trên màn hình “Xác thực email đăng ký”, nhập mã rồi chọn “Xác thực và tạo tài khoản”. Sau đó bạn có thể đăng nhập vào TripLoom.",
        "unexpected": "Nếu bạn không đăng ký tài khoản TripLoom, hãy bỏ qua thư này.",
    },
    "PASSWORD_RESET": {
        "title": "Đặt lại mật khẩu",
        "code_label": "Mã khôi phục mật khẩu",
        "header_color": "#223651",
        "panel_color": "#eff4fa",
        "panel_border": "#cedbeb",
        "intro": "TripLoom đã nhận được yêu cầu đặt lại mật khẩu cho tài khoản của bạn.",
        "instruction": "Trên màn hình “Đặt mật khẩu mới”, nhập mã và điền mật khẩu mới vào cả hai ô. Chọn “Đặt lại mật khẩu”, sau đó đăng nhập bằng mật khẩu vừa đặt.",
        "unexpected": "Nếu bạn không yêu cầu đặt lại mật khẩu, hãy bỏ qua thư này. Mật khẩu hiện tại của bạn vẫn giữ nguyên.",
    },
}


def unavailable(meta=None):
    return Problem(503, "EMAIL_DELIVERY_FAILED", "Chưa gửi được email. Vui lòng kiểm tra cấu hình thư hoặc thử lại sau.", meta=meta)


def check_mail_config():
    if settings.EMAIL_BACKEND.endswith("smtp.EmailBackend") and not (settings.EMAIL_HOST_USER and settings.EMAIL_HOST_PASSWORD):
        raise unavailable()


def deliver(challenge, code):
    context = {
        **OTP_EMAILS[challenge.purpose],
        "code": code,
        "expires": timezone.localtime(challenge.expires_at).strftime("%H:%M:%S · %d/%m/%Y"),
    }
    try:
        count = send_mail(
            f"TripLoom · {context['title']}",
            render_to_string("accounts/email/otp.txt", context),
            settings.DEFAULT_FROM_EMAIL, [challenge.bucket_id],
            html_message=render_to_string("accounts/email/otp.html", context),
            fail_silently=False,
        )
        if count == 1:
            return True
    except (OSError, ValueError):
        pass
    # Late failures must never invalidate a newer send.
    OtpChallenge.objects.filter(pk=challenge.pk, nonce=challenge.nonce, used=False).update(delivery_failed=True, digest="")
    logger.warning("OTP email delivery failed (%s)", challenge.purpose)
    return False


def queue_reset(challenge, code, eligible):
    # Reserve a slot for either outcome so queue saturation cannot disclose membership.
    if not _slots.acquire(blocking=False):
        OtpChallenge.objects.filter(pk=challenge.pk, nonce=challenge.nonce).update(delivery_failed=True, digest="")
        raise unavailable()

    def worker():
        try:
            close_old_connections()
            if eligible:
                deliver(challenge, code)
        finally:
            close_old_connections()
            _slots.release()

    _pool.submit(worker)
