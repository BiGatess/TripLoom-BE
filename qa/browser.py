"""Run explicitly with manage.py test qa.browser. Uses Chrome and a disposable PostgreSQL test DB."""
import os
import secrets
import shutil
import subprocess
import time
from unittest.mock import patch
from pathlib import Path
from urllib.error import URLError
from urllib.request import urlopen

from django.core import mail
from django.test import LiveServerTestCase, override_settings
from playwright.sync_api import expect, sync_playwright

from accounts.models import User
from accounts.mail import unavailable
from accounts.tests import mail_code

FE = Path(__file__).resolve().parents[2] / "FE"
ORIGIN = "http://localhost:5175"


@override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend", STATIC_URL="/static/",
                   CORS_ALLOWED_ORIGINS=[ORIGIN], CSRF_TRUSTED_ORIGINS=[ORIGIN])
class AccountBrowserTest(LiveServerTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.vite = subprocess.Popen(
            [shutil.which("node"), "node_modules/vite/bin/vite.js", "--host", "localhost",
             "--port", "5175", "--strictPort"],
            cwd=FE, env={**os.environ, "VITE_API_BASE_URL": f"{cls.live_server_url}/api/v1",
                         "VITE_DATA_SOURCE": "api", "VITE_ENABLE_DEV_TOOLS": "false"},
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        cls.addClassCleanup(cls.stop_vite)
        for _ in range(100):
            if cls.vite.poll() is not None:
                raise RuntimeError("Vite test chưa khởi động được trên cổng 5175.")
            try:
                with urlopen(ORIGIN + "/@vite/client", timeout=1):
                    return
            except URLError:
                time.sleep(0.1)
        raise RuntimeError("Vite test khởi động quá thời hạn.")

    @classmethod
    def stop_vite(cls):
        cls.vite.terminate()
        cls.vite.wait(timeout=10)

    @override_settings(SEPAY_ACCOUNT_NAME="")
    def test_booking_checkout_retry_and_free(self):
        from bookings.models import Booking, Payment
        from bookings.tests import service_fixture

        paid, free = service_fixture(), service_fixture(price=0)
        password = secrets.token_urlsafe(20)
        user = User.objects.create_user("booking@example.test", password, full_name="Khách kiểm thử", phone="0912345678")
        admin = User.objects.create_superuser("support@example.test", password, full_name="Quản trị")
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel="chrome")
            try:
                page = browser.new_page()
                page.set_default_timeout(12000)
                target = "/dat-dich-vu/" + paid.pk
                self.login_member(page, user.email, password, target)
                page.locator("#b01Guests").fill("1")
                # Real cross-origin POST commits successfully; discard its response at the FE boundary.
                page.evaluate("""() => {
                    const send = window.fetch.bind(window);
                    window.fetch = async (url, init) => {
                        const response = await send(url, init);
                        if (String(url).endsWith('/bookings') && init?.method === 'POST' && response.status === 201) {
                            window.fetch = send;
                            throw new TypeError('Lost response');
                        }
                        return response;
                    };
                }""")
                page.locator("#b01SubmitBtn").click()
                expect(page.locator("#retryBooking")).to_be_visible()
                page.reload(wait_until="domcontentloaded")
                expect(page.locator("#checkPaymentBtn")).to_be_visible()
                booking_id = page.url.split("/")[-1]
                expect(page.locator("#b04Root")).to_contain_text("Chưa cấu hình nhận chuyển khoản")
                expect(page.locator("#b04Root [data-copy], #b04Root svg[role=img]")).to_have_count(0)
                page.locator("#checkPaymentBtn").click()
                expect(page.locator("#checkPaymentBtn")).to_be_enabled()
                staff = browser.new_page()
                staff.goto(ORIGIN + "/admin/bookings/" + booking_id, wait_until="domcontentloaded")
                staff.locator("#adminLoginEmail").fill(admin.email)
                staff.locator("#adminLoginPwd").fill(password)
                staff.locator("#adminLoginSubmitBtn").click()
                expect(staff.locator("#a08NoteInput")).to_be_visible()
                staff.locator("#a08NoteInput").fill("Thông tin riêng cho vận hành")
                staff.locator("#a08NoteBtn").click()
                expect(staff.locator("#a08Root")).to_contain_text("Thông tin riêng cho vận hành")
                page.goto(ORIGIN + "/don-dich-vu/" + booking_id, wait_until="domcontentloaded")
                expect(page.locator("#b03CancelBtn")).to_be_visible()
                expect(page.locator("body")).not_to_contain_text("Thông tin riêng cho vận hành")
                page.locator("#b03CancelBtn").click()
                page.locator("#confirmReasonInput").fill("Tôi muốn đổi ngày tham quan")
                page.locator("[data-confirm-submit]").click()
                expect(page.locator("body")).to_contain_text("Đã hủy đơn và giải phóng chỗ")
                page.reload(wait_until="domcontentloaded")
                expect(page.locator("body")).to_contain_text("Đã hủy")
                staff.goto(ORIGIN + "/admin/bookings", wait_until="domcontentloaded")
                expect(staff.locator("#a07Table")).to_contain_text(booking_id)
                page.goto(ORIGIN + "/dat-dich-vu/" + free.pk + "?guests=1", wait_until="domcontentloaded")
                page.locator("#b01SubmitBtn").click()
                page.wait_for_url(ORIGIN + "/don-dich-vu/**")
                page.reload(wait_until="domcontentloaded")
                expect(page.locator("body")).to_contain_text("Đã xác nhận · Miễn phí")
                expect(page.locator("#b03Countdown, #checkPaymentBtn, [data-copy]")).to_have_count(0)
                page.goto(ORIGIN + "/don-dich-vu", wait_until="domcontentloaded")
                expect(page.locator("body")).to_contain_text(booking_id)
            finally:
                browser.close()
        self.assertEqual(Booking.objects.filter(owner=user).count(), 2)
        self.assertCountEqual(Payment.objects.values_list("status", flat=True), ["FAILED", "NOT_REQUIRED"])

    @override_settings(SEPAY_GATEWAY="MB", SEPAY_ACCOUNT_NUMBER="0001234", SEPAY_ACCOUNT_NAME="QA RECEIVER",
                       SEPAY_QR_ACCOUNT="", SEPAY_SUB_ACCOUNT="", SEPAY_WEBHOOK_SECRET="browser-fixture")
    def test_sepay_checkout_poll_and_receipt(self):
        import hashlib
        import hmac
        import json
        from django.core.management import call_command
        from django.utils import timezone
        from bookings.models import PaymentReceipt
        from bookings.services import create
        from bookings.tests import service_fixture, request_for

        password = secrets.token_urlsafe(20)
        owner = User.objects.create_user("qr@example.test", password, full_name="Khách kiểm thử")
        req = request_for(service_fixture(price=100000))
        result, _ = create(owner, req, req["idempotencyKey"])
        code = result["payment"]["paymentCode"]
        target = "/thanh-toan/" + result["booking"]["id"]
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel="chrome")
            try:
                context = browser.new_context(permissions=["clipboard-read", "clipboard-write"])
                # Keep test order metadata local. The API-supplied QR URL is asserted below.
                context.route("https://vietqr.app/**", lambda route: route.fulfill(status=200, content_type="image/svg+xml",
                              body='<svg xmlns="http://www.w3.org/2000/svg" width="1" height="1"/>'))
                page = context.new_page()
                self.login_member(page, owner.email, password, target)
                qr = page.get_by_role("img", name="Mã QR chuyển khoản cho đơn này")
                expect(qr).to_have_attribute("src", "https://vietqr.app/img?acc=0001234&bank=MB&amount=100000&des=" + code)
                expect(page.locator("#transferPanel")).to_contain_text("QA RECEIVER")
                page.get_by_role("button", name="Sao chép Nội dung chuyển khoản").click()
                self.assertEqual(page.evaluate("navigator.clipboard.readText()"), code)
                page.reload(wait_until="domcontentloaded")
                expect(qr).to_be_visible()
                page.locator("#checkPaymentBtn").click()
                expect(page.locator("#checkFeedback")).to_contain_text("Chưa ghi nhận")
                body = json.dumps({"id": 12, "gateway": "MB", "accountNumber": "0001234", "transferType": "in",
                                   "transferAmount": 100000, "code": code, "content": code,
                                   "transactionDate": timezone.localtime().strftime("%Y-%m-%d %H:%M:%S")})
                stamp = str(int(time.time()))
                signature = hmac.new(b"browser-fixture", (stamp+"."+body).encode(), hashlib.sha256).hexdigest()
                response = page.request.post(self.live_server_url + "/api/v1/payments/sepay/webhook", data=body,
                            headers={"Content-Type": "application/json", "X-SePay-Timestamp": stamp,
                                     "X-SePay-Signature": "sha256="+signature})
                self.assertEqual((response.status, response.json()), (201, {"success": True}))
                page.wait_for_url(ORIGIN + target + "/ket-qua", timeout=15000)
                page.reload(wait_until="domcontentloaded")
                expect(page.locator("#b05Root")).to_contain_text("Đơn đã xác nhận")
                expect(page.locator("[data-copy]")).to_have_count(0)
            finally:
                browser.close()
        call_command("send_payment_receipts")
        self.assertEqual(PaymentReceipt.objects.get().status, "SENT")
        self.assertEqual(mail.outbox[-1].to, [owner.email])

    def test_catalog_pages(self):
        from datetime import timedelta
        from django.utils import timezone
        from catalog.models import Destination, TravelService, ServiceReservation

        email = "catalog@example.test"
        password = "Aa1" + secrets.token_urlsafe(16)
        User.objects.create_superuser(email, password, full_name="Quản trị kiểm thử")
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel="chrome")
            try:
                admin = browser.new_page()
                admin.set_default_timeout(10000)
                admin.goto(ORIGIN + "/admin/categories", wait_until="domcontentloaded")
                admin.locator("#adminLoginEmail").fill(email)
                admin.locator("#adminLoginPwd").fill(password)
                admin.locator("#adminLoginSubmitBtn").click()
                expect(admin.locator("#addCatBtn")).to_be_enabled()
                expect(admin.locator("#cityForm")).to_have_count(0)
                admin.locator("#addCatBtn").click()
                admin.locator("#catCity").fill("Huế")
                admin.locator("#catName").fill("Di sản Huế")
                admin.locator("#catDesc").fill("Danh mục văn hóa Huế")
                admin.locator("#catSaveBtn").click()
                expect(admin.locator("#catTableWrap")).to_contain_text("Di sản Huế")
                expect(admin.locator("#catTableWrap")).to_contain_text("CAT-")
                admin.locator("#addCatBtn").click()
                admin.locator("#catCity").fill("Hà Nội")
                admin.locator("#catName").fill("Bảo tàng")
                admin.locator("#catDesc").fill("Các bảo tàng Hà Nội")
                admin.locator("#catSaveBtn").click()
                expect(admin.locator("#catTableWrap")).to_contain_text("Bảo tàng")
                admin.locator("#catCityFilter").select_option("Hà Nội", force=True)
                expect(admin.locator("#catTableWrap")).not_to_contain_text("Di sản Huế")
                admin.goto(ORIGIN + "/admin/destinations/new", wait_until="domcontentloaded")
                expect(admin.locator("#a04Category")).to_be_disabled()
                admin.locator("#a04Region").select_option("Huế", force=True)
                expect(admin.locator("#a04Category option")).to_have_count(2)
                admin.locator("#a04Category").select_option(label="Di sản Huế", force=True)
                admin.locator("#a04Name").fill("Vườn Huế")
                admin.locator("#a04Address").fill("Số 12 đường làng")
                admin.locator("#a04Desc").fill("Vườn cây cạnh đình làng")
                admin.locator("#a04SaveBtn").click()
                expect(admin.locator("#a03Table")).to_contain_text("Vườn Huế")
                dest_edit = admin.locator("#a03Table a[href$='/edit']").first
                dest_id = dest_edit.get_attribute("href").split("/")[-2]
                dest_edit.click()
                admin.locator("#a04Cost").fill("0")
                admin.locator("#a04SaveBtn").click()
                expect(admin.locator("#a03Table")).to_contain_text("Vườn Huế")
                admin.goto(ORIGIN + "/admin/services/new", wait_until="domcontentloaded")
                expect(admin.locator("#a06Type")).to_have_value("")
                expect(admin.locator("#a06Price")).to_have_value("")
                expect(admin.locator("#a06Cap")).to_have_value("")
                admin.locator("#a06Dest").select_option(dest_id, force=True)
                admin.locator("#a06Price").fill("0")
                admin.locator("#a06Name").fill("Tour vườn Huế")
                admin.locator("#a06Desc").fill("Tham quan vườn cùng hướng dẫn viên")
                admin.locator("#a06Cap").fill("8")
                admin.locator("#a06SaveBtn").click()
                expect(admin.locator("#a05Table")).to_contain_text("Tour vườn Huế")
                service_edit = admin.locator("#a05Table a[href$='/edit']").first
                service_id = service_edit.get_attribute("href").split("/")[-2]
                service_edit.click()
                admin.locator("#a06Price").fill("50000")
                admin.locator("#a06SaveBtn").click()
                expect(admin.locator("#a05Table")).to_contain_text("Tour vườn Huế")
                day = timezone.localdate() + timedelta(days=2)
                # PostgreSQL fixtures use their own connection outside Playwright's event loop.
                from concurrent.futures import ThreadPoolExecutor
                from django.db import connection
                def reserve():
                    try:
                        ServiceReservation.objects.create(service_id=service_id, service_date=day, guest_count=3, status="CONFIRMED")
                    finally:
                        connection.close()
                with ThreadPoolExecutor(max_workers=1) as worker:
                    worker.submit(reserve).result(timeout=5)
                guest = browser.new_page()
                guest.set_default_timeout(10000)
                guest.goto(ORIGIN + "/", wait_until="domcontentloaded")
                expect(guest.locator("#featuredGrid")).to_contain_text("Vườn Huế")
                guest.locator("#homeCategoryLinks").get_by_text("Di sản Huế").click()
                guest.locator("#filterRegionSelect").select_option("Huế", force=True)
                expect(guest.locator("#filterCategorySelect option")).to_have_count(2)
                guest.locator("#filterQueryInput").fill("Vườn")
                guest.locator("#filterQueryInput").press("Enter")
                expect(guest.locator("#searchResults")).to_contain_text("Vườn Huế")
                guest.locator("#searchResults a[href^='/dia-diem/" + dest_id + "']").first.click()
                link = guest.locator("a[href='/dich-vu/" + service_id + "']")
                expect(link.first).to_be_visible()
                link.first.click()
                guest.locator("#svcDateInput").fill(day.isoformat())
                expect(guest.locator("#availabilityBox")).to_contain_text("5 / 8")
                guest.reload(wait_until="domcontentloaded")
                expect(guest.locator("#availabilityBox")).to_contain_text("5 / 8")
                for label, status in [("Kích hoạt", "HIDDEN"), ("Ẩn", "ACTIVE")]:
                    admin.locator("[data-toggle-svc]").click()
                    admin.locator("[data-confirm-submit]").click()
                    expect(admin.locator("[data-toggle-svc]")).to_have_text(label)
                    guest.reload(wait_until="domcontentloaded")
                    if status == "HIDDEN":
                        expect(guest.locator("#svcDateInput")).to_have_count(0)
                        expect(guest.get_by_role("heading", name="Không tìm thấy dịch vụ")).to_be_visible()
                    else:
                        expect(guest.locator("#availabilityBox")).to_contain_text("5 / 8")
            finally:
                browser.close()

        self.assertEqual(Destination.objects.get(pk=dest_id).estimated_cost_vnd, 0)
        service = TravelService.objects.get(pk=service_id)
        self.assertEqual((service.price_per_guest_vnd, service.status, service.version), (50000, "ACTIVE", 4))

    def login_member(self, page, email, password, target):
        page.goto(ORIGIN + "/dang-nhap?redirect=" + target, wait_until="domcontentloaded")
        page.locator("#loginEmail").fill(email)
        page.locator("#loginPassword").fill(password)
        page.locator("#loginSubmitBtn").click()
        page.wait_for_url(ORIGIN + target)

    def test_favorites_and_review_pages(self):
        from feedback.tests import place
        from feedback.models import Favorite, Review
        dest = place()
        email, staff_email = "visitor@example.test", "reviewer@example.test"
        password = "Aa1" + secrets.token_urlsafe(16)
        User.objects.create_user(email, password, full_name="Khách du lịch")
        User.objects.create_user(staff_email, password, full_name="Kiểm duyệt", role="STAFF", permissions=["STAFF_REVIEW"])
        detail = "/dia-diem/" + dest.pk
        comment = "Địa điểm rất đáng tham quan"
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel="chrome")
            try:
                member = browser.new_page()
                self.login_member(member, email, password, detail)
                member.locator("#detailFavBtn").click()
                expect(member.locator("#detailFavBtn")).to_have_attribute("data-is-fav", "1")
                member.locator("#reviewComment").fill(comment)
                member.locator("#reviewSubmitBtn").click()
                expect(member.locator("#reviewSubmitBtn")).to_contain_text("Cập nhật")
                member.goto(ORIGIN + "/yeu-thich", wait_until="domcontentloaded")
                expect(member.locator("main")).to_contain_text(dest.name)
                member.reload(wait_until="domcontentloaded")
                member.locator("[data-fav-toggle]").click()
                expect(member.locator("main")).to_contain_text("Bạn chưa có địa điểm yêu thích")
                staff = browser.new_page()
                staff.goto(ORIGIN + "/admin/reviews", wait_until="domcontentloaded")
                staff.locator("#adminLoginEmail").fill(staff_email)
                staff.locator("#adminLoginPwd").fill(password)
                staff.locator("#adminLoginSubmitBtn").click()
                staff.locator("[data-mod-rv]").click()
                staff.locator("#a09Reason").fill("Nội dung phù hợp")
                staff.locator("#a09SubmitBtn").click()
                expect(staff.locator("#a09ModForm")).to_have_count(0)
                guest = browser.new_page()
                guest.goto(ORIGIN + detail, wait_until="domcontentloaded")
                expect(guest.get_by_text(comment, exact=True)).to_be_visible()
                member.goto(ORIGIN + "/danh-gia-cua-toi", wait_until="domcontentloaded")
                member.locator("[data-edit-rv]").click()
                member.locator("#editRvComment").fill("Nội dung vừa được cập nhật")
                member.locator("#editRvSubmit").click()
                expect(member.locator("#editReviewForm")).to_have_count(0)
                guest.reload(wait_until="domcontentloaded")
                expect(guest.get_by_role("heading",name=dest.name,exact=True)).to_be_visible()
                expect(guest.get_by_text(comment, exact=True)).to_have_count(0)
            finally:
                browser.close()
        self.assertFalse(Favorite.objects.exists())
        self.assertEqual(Review.objects.get().status, "PENDING")

    @override_settings(GEMINI_API_KEY="")
    def test_planning_pages(self):
        from feedback.tests import place
        from planning.tests import TestProvider
        from planning.models import Itinerary
        dest = place()
        password = "Aa1" + secrets.token_urlsafe(16)
        email = "planner@example.test"
        User.objects.create_user(email, password, full_name="Người lập kế hoạch")
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel="chrome")
            try:
                page = browser.new_page()
                page.set_default_timeout(10000)
                self.login_member(page, email, password, "/lap-lich-trinh")
                page.locator("#wizNextBtn").click()
                page.locator("#wizNextBtn").click()
                page.locator("#wizSubmitBtn").click()
                expect(page.locator("#recRoot")).to_contain_text(dest.name)
                page.reload(wait_until="domcontentloaded")
                page.locator("#generateAiBtn").click()
                expect(page.locator("#aiGenStatus")).to_contain_text("chưa cấu hình")
                with patch("planning.providers.get_provider", return_value=TestProvider()):
                    page.locator("#generateAiBtn").click()
                    expect(page.locator("#itineraryRoot")).to_contain_text("Thăm đình làng")
                    page.locator("#saveOfficialBtn").click()
                    page.wait_for_url(lambda url: "/lich-trinh/" in url and "/nhap/" not in url)
                    expect(page.locator("#itineraryRoot")).to_contain_text("Đã lưu chính thức")
                    page.locator("[data-act-edit]").first.click()
                    page.locator("#u06Title").fill("Buổi sáng khám phá")
                    page.locator("#u06SubmitBtn").click()
                    expect(page.locator("#discardDraftBtn")).to_be_visible()
                    page.reload(wait_until="domcontentloaded")
                    expect(page.locator("#itineraryRoot")).to_contain_text("Buổi sáng khám phá")
                    page.locator("#discardDraftBtn").click()
                    page.locator("[data-confirm-submit]").click()
                    expect(page.locator("#itineraryRoot")).not_to_contain_text("Buổi sáng khám phá")
                    page.locator("#openRegenBtn").click()
                    page.locator("#u07GenerateBtn").click()
                    expect(page.locator("#u07ApplyBtn")).to_be_enabled()
                    page.locator("#u07ApplyBtn").click()
                    expect(page.locator("#discardDraftBtn")).to_be_visible()
                    page.locator("#saveOfficialBtn").click()
                    expect(page.locator("#discardDraftBtn")).to_have_count(0)
                page.goto(ORIGIN + "/lich-trinh-cua-toi", wait_until="domcontentloaded")
                page.locator("[data-clone-it]").click()
                page.locator("#u09CloneTitle").fill("Lịch trình sao chép")
                page.locator("#u09CloneSubmit").click()
                expect(page.locator("#itineraryRoot")).to_contain_text("Lịch trình sao chép")
                # Exercise the independent-panel error path now that the booking API exists.
                page.route("**/api/v1/bookings?*", lambda route: route.fulfill(status=404,
                           content_type="application/json", body='{"code":"NOT_FOUND"}'), times=1)
                page.goto(ORIGIN + "/ca-nhan", wait_until="domcontentloaded")
                expect(page.locator("#recentTrips")).to_contain_text("Lịch trình sao chép")
                expect(page.locator("#recentBookings")).to_contain_text("Chức năng đặt dịch vụ hiện chưa khả dụng")
                page.locator("#retryBookings").click()
                expect(page.locator("#recentBookings")).to_contain_text("Chưa có đơn dịch vụ nào")
                expect(page.locator("#recentTrips")).to_contain_text("Lịch trình sao chép")
                page.reload(wait_until="domcontentloaded")
                expect(page.locator("#recentTrips")).to_contain_text("Lịch trình sao chép")
                page.route("**/auth/session", lambda route: route.abort(), times=1)
                page.reload(wait_until="domcontentloaded")
                expect(page.locator("#retrySession")).to_be_visible()
                self.assertTrue(page.url.endswith("/ca-nhan"))
                page.locator("#retrySession").click()
                expect(page.locator("#recentTrips")).to_contain_text("Lịch trình sao chép")
                page.goto(ORIGIN + "/lich-trinh-cua-toi", wait_until="domcontentloaded")
                expect(page.locator("[data-del-it]")).to_have_count(2)
                page.locator("[data-del-it]").first.click()
                page.locator("[data-confirm-submit]").click()
                expect(page.locator("[data-del-it]")).to_have_count(1)
            finally:
                browser.close()
        self.assertEqual(Itinerary.objects.count(), 2)
        self.assertEqual(Itinerary.objects.filter(deleted_at=None).count(), 1)

    @override_settings(GEMINI_API_KEY="")
    def test_chat_failure_retry_history_and_text(self):
        from accounts.errors import Problem
        password = "Aa1" + secrets.token_urlsafe(16)
        email = "chat-browser@example.test"
        User.objects.create_user(email, password, full_name="Khách thử")
        with sync_playwright() as playwright, patch("planning.providers.get_provider") as factory:
            browser = playwright.chromium.launch(channel="chrome")
            try:
                page = browser.new_page()
                self.login_member(page, email, password, "/chat")
                page.locator("#emptyNewConvBtn").click()
                page.locator("#chatInput").fill("Nên đi đâu?")
                factory.return_value.chat.side_effect = Problem(503, "AI_ERROR", "Gemini tạm ngắt.")
                page.locator("#chatComposer button").click()
                expect(page.locator("[data-retry-msg]")).to_be_visible()
                expect(page.locator("#chatInput")).to_have_value("Nên đi đâu?")
                factory.return_value.chat.side_effect = None
                factory.return_value.chat.return_value = "Gợi ý <strong>tham quan</strong>"
                page.locator("[data-retry-msg]").click()
                expect(page.locator("#chatMessages")).to_contain_text("Gợi ý <strong>tham quan</strong>")
                expect(page.locator("#chatMessages strong")).to_have_count(0)
                page.reload(wait_until="domcontentloaded")
                expect(page.locator("#chatMessages")).to_contain_text("Nên đi đâu?")
                page.locator("#chatInput").fill("Hỏi thêm buổi chiều")
                page.locator("#chatComposer button").click()
                expect(page.locator("#chatMessages")).to_contain_text("Hỏi thêm buổi chiều")
                self.assertEqual(len(factory.return_value.chat.call_args.args[0]["history"]),1)
            finally:
                browser.close()

    def test_staff_invitation_pages(self):
        admin_email = "qa-admin@example.test"
        email = "qa-staff@example.test"
        admin_password, staff_password = ["Aa1" + secrets.token_urlsafe(16) for _ in range(2)]
        User.objects.create_superuser(admin_email, admin_password, full_name="QA Admin")
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel="chrome")
            try:
                admin = browser.new_page()
                admin.goto(ORIGIN + "/admin/staff", wait_until="domcontentloaded")
                admin.locator("#adminLoginEmail").fill(admin_email)
                admin.locator("#adminLoginPwd").fill(admin_password)
                admin.locator("#adminLoginSubmitBtn").click()
                expect(admin.locator("#a12FilterForm")).to_be_visible()
                admin.goto(ORIGIN + "/admin/staff/new", wait_until="domcontentloaded")
                admin.locator("#a13Code").fill("qa-001")
                admin.locator("#a13Name").fill("Nhân viên QA")
                admin.locator("#a13Email").fill(email)
                admin.locator('[name="a13Perms"][value="STAFF_PAYMENT_VIEW"]').check()
                with patch("accounts.mail.check_mail_config", side_effect=unavailable()):
                    admin.locator("#a13SubmitBtn").click()
                    expect(admin.locator("#a14Root")).to_contain_text("Chưa gửi được email")
                admin.locator("#a14ResendBtn").click()
                expect(admin.locator("#a14Root")).to_contain_text("Đã gửi mã kích hoạt.")
                self.assertEqual(len(mail.outbox), 1)

                guest = browser.new_page()
                guest.goto(ORIGIN + "/kich-hoat-nhan-vien", wait_until="domcontentloaded")
                expect(guest.locator("#actEmail")).to_have_value("")
                guest.locator("#actEmail").fill(email)
                guest.locator("[data-otp-digit]").first.fill(mail_code())
                guest.locator("#actPwd").fill(staff_password)
                guest.locator("#actConfirmPwd").fill(staff_password)
                guest.locator("#actSubmitBtn").click()
                expect(guest.get_by_role("heading", name="Kích hoạt thành công")).to_be_visible()
                guest.goto(ORIGIN + "/admin/staff", wait_until="domcontentloaded")
                guest.locator("#adminLoginEmail").fill(email)
                guest.locator("#adminLoginPwd").fill(staff_password)
                guest.locator("#adminLoginSubmitBtn").click()
                expect(guest.get_by_text("Chức năng này chỉ dành cho Quản trị viên hệ thống.")).to_be_visible()

                admin.reload(wait_until="domcontentloaded")
                admin.locator("#a14Name").fill("Tên đã sửa")
                admin.locator("#a14SaveBtn").click()
                expect(admin.get_by_role("heading", name="Tên đã sửa")).to_be_visible()
                admin.locator("#openA15Btn").click()
                admin.locator('[name="a15Perms"][value="STAFF_REVIEW"]').check()
                admin.locator("#a15Reason").fill("Phân công kiểm duyệt")
                admin.locator("#a15Submit").click()
                expect(admin.locator("#a15Form")).to_have_count(0)
                guest.reload(wait_until="domcontentloaded")
                expect(guest.locator("#adminLoginEmail")).to_be_visible()
                for action, next_label in [("Khóa tài khoản", "Mở khóa tài khoản"), ("Mở khóa tài khoản", "Khóa tài khoản")]:
                    expect(admin.locator("#openA16Btn")).to_contain_text(action)
                    admin.locator("#openA16Btn").click()
                    admin.locator("#confirmReasonInput").fill("Kiểm tra trạng thái")
                    admin.locator("[data-confirm-submit]").click()
                    expect(admin.locator("#openA16Btn")).to_contain_text(next_label)
                admin.get_by_role("link", name="Xem nhật ký").click()
                expect(admin.locator("#a17Table")).to_contain_text("Phân công kiểm duyệt")
                admin.locator("[data-open-log]").first.click()
                expect(admin.locator("[data-modal-body]")).to_contain_text("QA Admin")
            finally:
                browser.close()
        user = User.objects.get(email=email)
        self.assertEqual((user.status, user.full_name), ("ACTIVE", "Tên đã sửa"))
        self.assertTrue(user.check_password(staff_password))

    def test_account_pages(self):
        email = "browser@example.test"
        reset_email = "reset-browser@example.test"
        password, changed, reset = ["Aa1" + secrets.token_urlsafe(16) for _ in range(3)]
        User.objects.create_user(reset_email, password, full_name="Khôi Phục")
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel="chrome")
            try:
                page = browser.new_page()
                page.set_default_timeout(10000)
                page.goto(ORIGIN + "/dang-ky", wait_until="domcontentloaded")
                page.locator("#regName").fill("Kiểm Thử")
                page.locator("#regEmail").fill(email)
                page.locator("#regPwd").fill(password)
                page.locator("#regConfirmPwd").fill(password)
                page.locator("#regSubmitBtn").click()
                expect(page.locator("#verifyForm")).to_be_visible()
                page.reload(wait_until="domcontentloaded")
                expect(page.locator("[data-otp-resend-btn]")).to_be_disabled()
                page.locator("[data-otp-digit]").first.fill(mail_code())
                page.locator("#verifySubmitBtn").click()
                expect(page.get_by_role("link", name="Đăng nhập ngay")).to_be_visible()

                page.goto(ORIGIN + "/admin/login", wait_until="domcontentloaded")
                page.locator("#adminLoginEmail").fill(email)
                page.locator("#adminLoginPwd").fill(password)
                page.locator("#adminLoginSubmitBtn").click()
                expect(page.locator("#adminLoginAlert")).to_contain_text("quyền")

                page.goto(ORIGIN + "/ca-nhan/ho-so", wait_until="domcontentloaded")
                page.locator("#loginEmail").fill(email)
                page.locator("#loginPassword").fill(password)
                page.locator("#loginSubmitBtn").click()
                page.locator("#profEditBtn").click()
                page.locator("#profDisplayName").fill("Tên Sau Sửa")
                page.locator("#profSaveBtn").click()
                expect(page.locator("#profViewPanel")).to_contain_text("Tên Sau Sửa")
                page.reload(wait_until="domcontentloaded")
                expect(page.locator("#profViewPanel")).to_contain_text("Tên Sau Sửa")
                page.locator("#pwdOpenBtn").click()
                page.locator("#pwdCurrent").fill(password)
                page.locator("#pwdNew").fill(changed)
                page.locator("#pwdConfirm").fill(changed)
                page.locator("#pwdSaveBtn").click()
                expect(page.locator("#changePasswordForm")).to_be_hidden()

                # Reset from a second browser session for an address with a fresh quota.
                guest = browser.new_page()
                guest.goto(ORIGIN + "/quen-mat-khau", wait_until="domcontentloaded")
                guest.locator("#forgotEmail").fill(reset_email)
                guest.locator("#forgotSubmitBtn").click()
                guest.locator("#forgotInfo a").click()
                expect(guest.locator("#resetForm")).to_be_visible()
                self.assertEqual(len(mail.outbox), 2)
                guest.locator("[data-otp-digit]").first.fill(mail_code())
                guest.locator("#resetNewPwd").fill(reset)
                guest.locator("#resetConfirmPwd").fill(reset)
                guest.locator("#resetSubmitBtn").click()
                expect(guest.get_by_role("heading", name="Đã cập nhật mật khẩu")).to_be_visible()
                guest.goto(ORIGIN + "/ca-nhan/ho-so", wait_until="domcontentloaded")
                expect(guest.locator("#loginForm")).to_be_visible()

                page.locator("[data-site-logout]:visible").first.click()
                page.locator("[data-confirm-submit]").click()
                page.wait_for_url(ORIGIN + "/")
                page.goto(ORIGIN + "/ca-nhan/ho-so", wait_until="domcontentloaded")
                expect(page.locator("#loginForm")).to_be_visible()
                page.goto(ORIGIN + "/dang-nhap", wait_until="domcontentloaded")
                page.locator("#loginEmail").fill(email)
                page.locator("#loginPassword").fill(changed)
                page.locator("#loginSubmitBtn").click()
                expect(page.locator("#profViewPanel")).to_contain_text("Tên Sau Sửa")
            finally:
                browser.close()
        user = User.objects.get(email=email)
        self.assertEqual(user.display_name, "Tên Sau Sửa")
        self.assertTrue(user.check_password(changed))
        self.assertTrue(User.objects.get(email=reset_email).check_password(reset))
