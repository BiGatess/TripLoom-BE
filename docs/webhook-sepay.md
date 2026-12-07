# Nhóm 8 · Chuyển khoản SePay, đối soát và email xác nhận

Điền URL sau vào Webhooks → Thêm webhook trên SePay, chọn sự kiện **Có tiền vào**, chọn đúng tài khoản ngân hàng đã liên kết (và VA nếu có), định dạng JSON và xác thực **HMAC-SHA256**.

`https://YOUR-TUNNEL.ngrok-free.dev/api/v1/payments/sepay/webhook`

| Biến trong BE/.env | Giá trị |
|---|---|
| SEPAY_WEBHOOK_HOST | Tên miền ngrok, không có https hoặc đường dẫn. Cấu hình hiện tại chỉ phục vụ route webhook trên host này. |
| SEPAY_WEBHOOK_SECRET | Khóa bí mật tạo ở bước Bảo mật của webhook. Sao chép trực tiếp vào BE/.env trên máy. |
| SEPAY_GATEWAY | Tên ngân hàng đúng như trường gateway trong payload của SePay. |
| SEPAY_ACCOUNT_NUMBER | Số tài khoản đúng trường accountNumber. Giữ cả số 0 đầu. |
| SEPAY_SUB_ACCOUNT | Số VA hoặc định danh subAccount nếu cần giới hạn theo VA. Để trống khi chỉ lọc theo ngân hàng và tài khoản chính. |
| SEPAY_ACCOUNT_NAME | Tên chủ tài khoản đúng như MB hiển thị khi tra cứu người thụ hưởng. Bắt buộc để hiển thị QR. |
| SEPAY_QR_ACCOUNT | Để trống nếu nhận vào tài khoản chính và không lọc subAccount. Với VA chính thức, nhập số VA nhận tiền đồng thời điền SEPAY_SUB_ACCOUNT. Với TKP theo nội dung, nhập số tài khoản chính và điền mã TKP ở SEPAY_SUB_ACCOUNT để BE ghép mã TKP cùng mã thanh toán trong nội dung. |

Khởi động lại Django sau khi điền thông tin. Tại Cấu hình chung → Cấu trúc mã thanh toán, thêm mẫu TL, hậu tố đúng 20 ký tự, chọn Số và chữ. BE phát mã mới theo mẫu này và vẫn nhận dạng mã cũ có 32 ký tự hậu tố từ nội dung chuyển khoản. Khi thiết lập, để tắt bộ lọc bỏ qua giao dịch thiếu mã để BE lưu các khoản cần đối soát. Dùng tài khoản nhận dành cho TripLoom nếu bật nhận mọi khoản tiền vào. Tách cấu hình, khóa và dữ liệu giữa Test Mode và Live.

Endpoint chỉ nhận POST, xác minh chữ ký trên timestamp và body gốc, giới hạn chênh lệch đồng hồ 5 phút. Chữ ký sai trả 401, thiếu cấu hình trả 503. Trả 201 với JSON thành công khi sự kiện đã ghi nhận hoặc đã xử lý trước đó. Kết quả nhận webhook và kết quả tất toán đơn là hai trạng thái riêng. Đi đúng tài khoản, đúng mã, đủ tiền và còn hạn mới xác nhận đơn. Đối chiếu lịch sử nhận bằng bảng bookings_sepaytransfer. Khoản phát sinh thêm sau tất toán hoặc khoản chuyển cho đơn miễn phí lưu riêng để rà soát.

Để xác minh từ SePay, dùng chức năng gửi thử, kiểm tra nhật ký gửi và phản hồi 201. Sau đó dùng một đơn thử còn hạn trong môi trường test và mô phỏng giao dịch khớp chính xác mã, tài khoản và số tiền. Kiểm tra trạng thái CONFIRMED / PAID và gửi lại cùng ID để kiểm tra tính duy nhất. Trang thanh toán hiện QR, người thụ hưởng, tài khoản, số tiền và nội dung BE cấp khi đơn còn đủ điều kiện. Việc xác minh giao dịch ngân hàng thật cần dùng tài khoản Live.

Mã nguồn nằm ở bookings/sepay.py (xác thực, phân loại và ghi nhận), bookings/models.py (sổ giao dịch), bookings/urls.py (route) và triploom/middleware.py (giới hạn tunnel). Chạy kiểm thử bằng `python manage.py test bookings` trong môi trường ảo của BE.

[Tài liệu xác thực SePay](https://developer.sepay.vn/vi/sepay-webhooks/xac-thuc) · [Payload và phản hồi webhook](https://developer.sepay.vn/vi/sepay-webhooks/tich-hop-webhook) · [Cấu hình mã thanh toán](https://developer.sepay.vn/vi/sepay-webhooks/cau-hinh-ma-thanh-toan)


## Chạy trên máy local

Trong Git Bash, chạy mỗi tiến trình trong một terminal riêng. Nếu tiến trình đã chạy thì dùng lại. Sau khi thay đổi cấu hình ngân hàng, khởi động lại BE. Sau khi thay đổi SMTP, khởi động lại cả worker gửi thư.

```bash
cd "/f/DATN CODE/BE"
./.venv/Scripts/python.exe manage.py migrate
./.venv/Scripts/python.exe manage.py runserver 127.0.0.1:8000
```

```bash
cd "/f/DATN CODE/FE"
npm run dev -- --host localhost --port 5173 --strictPort
```

```bash
cd "/f/DATN CODE/BE"
./.venv/Scripts/python.exe manage.py send_payment_receipts --watch
```

```bash
cd "/f/DATN CODE/BE"
./.venv/Scripts/python.exe manage.py expire_bookings --watch
```

Khi tunnel đã dừng, chạy `ngrok http http://127.0.0.1:8000 --url https://YOUR-TUNNEL.ngrok-free.dev --inspect=false` và giữ tiến trình mở trong khi kiểm tra từ SePay. Frontend local dùng chế độ API. Tại SePay bấm **Gửi thử**, kỳ vọng HTTP 201 và `{"success":true}`. Mẫu kết nối có ID 0 được xác thực HMAC và kết thúc ngay, không tạo khoản thu hay thư.

## Quy tắc và kiểm tra thủ công

1. Đăng nhập bằng tài khoản khách có email bạn kiểm tra được, đặt một dịch vụ có phí. QR và các nút sao chép dùng số tiền snapshot, số tài khoản và nội dung do BE trả. Đối chiếu cả tên người thụ hưởng trong ứng dụng ngân hàng. Tải lại để kiểm tra mã đơn và hạn vẫn giữ nguyên. Đơn miễn phí đi thẳng đến chi tiết.
2. Ở chế độ Test của SePay với cấu hình test riêng, gửi một giao dịch khớp cho đơn còn hạn. FE thăm dò mỗi 5 giây sau khi kết thúc lần tra cứu trước. Có thể bấm **Kiểm tra thanh toán**. Khi BE ghi nhận, FE chuyển sang kết quả. Kiểm tra mã đơn, số tiền và thời điểm xác nhận trong thư. Muốn xác minh đường Live cần có khoản chuyển thực sự và xác nhận thư trong hộp nhận.
3. Với một đơn khác giá 100.000 đồng, gửi hai giao dịch test 20.000 và 100.000 đồng theo thứ tự. Vào **Quản trị → Thanh toán**, tìm theo mã đơn. Hai giao dịch còn nguyên, tổng 120.000 đồng. Admin chỉ có thể ghi nhận xử lý bên ngoài hoặc bỏ qua. Quyết định lưu lý do, người xử lý và thời gian. Payment giữ NEEDS_REVIEW và đơn hết hạn sẽ nhả chỗ. Nếu đã tất toán trước khi nhận thêm tiền, đơn vẫn PAID, khoản thêm có hồ sơ đối soát riêng.
4. Admin có thể xác nhận từ NEEDS_REVIEW khi chỉ có đúng một giao dịch hợp lệ khớp toàn bộ số tiền, tổng đúng và đơn còn hạn. BE kiểm tra lại dưới khóa. Nhân viên STAFF_PAYMENT_VIEW chỉ xem. Giao dịch chưa xác định được đơn cho phép xử lý ngoài hệ thống hoặc bỏ qua. Các trường hợp trễ hạn dùng đối soát kể cả khi ngân hàng đã ghi nhận trước hạn.
5. Để kiểm tra worker sau khi có thanh toán, chạy lệnh dưới đây từ BE. Một payment mới chuyển PAID có đúng một tác vụ. SENT ghi nhận SMTP đã chấp nhận. QUEUED là đang chờ hoặc chờ thử lại sau lỗi xác định; FAILED là đã hết 4 lần thử. Mất kết nối khi chờ kết quả SMTP hoặc tác vụ SENDING bị gián đoạn quá 10 phút chuyển UNCERTAIN. Kiểm tra hộp nhận/nhật ký nhà cung cấp trước khi cân nhắc gửi thư thủ công. Worker chỉ nhận tác vụ QUEUED.

```bash
./.venv/Scripts/python.exe manage.py shell -c "from bookings.models import PaymentReceipt; from django.db.models import Count; print(list(PaymentReceipt.objects.values('status').annotate(total=Count('id'))))"
```

## Bản đồ mã nguồn

| Thay đổi | File |
|---|---|
| Nhật ký giao dịch, thời điểm xác nhận cố định, tác vụ gửi thư duy nhất | `bookings/models.py`, migration `bookings/0003` trong `bookings/migrations/` |
| Tiếp nhận và khớp tiền, khóa khi xác nhận | `bookings/sepay.py`, `bookings/services.py` |
| Bốn API quản trị, lọc, phân quyền và quyết định đối soát | `bookings/payment_admin.py`, `bookings/urls.py` |
| Cấu hình người thụ hưởng và dữ liệu QR | `triploom/settings.py`, `.env.example`, `bookings/serializers.py` |
| Gửi thư sau commit, văn bản và HTML | `bookings/receipts.py`, `bookings/templates/bookings/receipt.*`, `bookings/management/commands/send_payment_receipts.py` |
| Dữ liệu API, mã QR, trạng thái, màn hình đối soát | `FE/src/api/contracts/booking.ts`, `FE/src/api/adapters/data-source.ts`, `FE/src/features/payments/`, `FE/src/features/bookings/pages/BookingDetailPage.ts` |
| Kiểm thử PostgreSQL, HMAC, SMTP và Chrome | `bookings/test_settlement.py`, `bookings/test_sepay.py`, `qa/browser.py` |

Migration giữ dữ liệu cũ, đối chiếu tổng thực nhận với sổ giao dịch đã liên kết và lấy dấu thời gian xác nhận lịch sử từ sự kiện CONFIRMED nếu có. Tác vụ gửi thư bắt đầu từ các lần xác nhận mới. Mỗi khoản thu hợp lệ, kể cả sau PAID, chỉ cộng một lần theo ID SePay. Thư ghi số tiền đã tất toán và thời điểm xác nhận riêng. Dữ liệu xử lý ngoài hệ thống lưu cùng hồ sơ quyết định và audit, giữ nguyên giao dịch gốc.

Để chạy lại các kiểm thử thanh toán trong BE, dùng `./.venv/Scripts/python.exe manage.py test bookings qa.browser.AccountBrowserTest.test_sepay_checkout_poll_and_receipt qa.browser.AccountBrowserTest.test_booking_checkout_retry_and_free`. PostgreSQL test dùng database riêng. Chrome kiểm tra URL QR, thao tác sao chép và chuyển trang khi một webhook test có chữ ký được xác nhận. Ảnh QR bên thứ ba được thay bằng ảnh kiểm thử trong ca trình duyệt, thư đi vào hộp thư trong bộ nhớ. [Tài liệu QR của SePay](https://developer.sepay.vn/vi/sepay-webhooks/tao-qr-va-form-thanh-toan)


## Kết quả kiểm tra khi bàn giao

- Django system check đạt, migration bookings.0003 đã áp dụng, migrate --check và makemigrations --check --dry-run đạt. 81 bài trên PostgreSQL test đạt, gồm 2 luồng Chrome.
- FE typecheck, 21 bài Vitest và build Vite đạt. Build kiểm tra ghi vào thư mục tạm.
- Probe HMAC ID 0 từ máy local và qua đúng tunnel công khai trả 201 cùng JSON thành công. Số giao dịch và số tác vụ thư giữ nguyên. Đường dẫn phiên đăng nhập qua tunnel trả 404.
- Chưa kiểm tra giao dịch ngân hàng Live hay thư thực nhận trong Gmail. Tại thời điểm kiểm tra, cấu hình còn thiếu SEPAY_ACCOUNT_NAME. Tên người thụ hưởng cần khớp thông tin MB.
