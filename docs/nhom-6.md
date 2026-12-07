# Nhóm 6 · Đặt dịch vụ và giữ chỗ

## Yêu cầu đã chốt và hợp đồng

Chín API dùng tiền tố `/api/v1`, session cookie và CSRF của nhóm 1. Trang đặt dịch vụ dùng API availability của nhóm 3.

| Thao tác | Phương thức và đường dẫn | Quyền và kết quả |
|---|---|---|
| Đặt dịch vụ | POST /bookings | Đăng nhập. Đơn mới trả 201, gửi lại hợp lệ trả 200, gồm booking và payment |
| Đơn của tôi | GET /bookings | Chỉ đơn của chủ phiên, có phân trang |
| Chi tiết đơn | GET /bookings/{id} | Chủ đơn, gồm booking và payment |
| Hủy đơn | POST /bookings/{id}/cancel | Chủ đơn, lý do 5–500 ký tự |
| Kiểm tra thanh toán | GET /payments/booking/{id}/status | Chủ đơn, đọc trạng thái mới nhất |
| Tra cứu hỗ trợ | GET /admin/bookings | Admin hoặc STAFF_BOOKING |
| Chi tiết hỗ trợ | GET /admin/bookings/{id} | Admin hoặc STAFF_BOOKING. Để xem bản ghi payment chi tiết, nhân viên cần thêm STAFF_PAYMENT_VIEW |
| Ghi chú | POST /admin/bookings/{id}/notes | Admin hoặc STAFF_BOOKING, nội dung 3–1000 ký tự |
| Hủy qua hỗ trợ | POST /admin/bookings/{id}/cancel | Admin hoặc STAFF_BOOKING, lý do nội bộ 5–500 ký tự |

Danh sách nhận `query`, `status`, `service_id`, `service_date`, `page`, `page_size` (1–100). Thứ tự là thời gian tạo giảm dần, sau đó mã đơn. Chi tiết của chủ khác trả 404. Ghi chú, nội dung timeline nội bộ và lý do hỗ trợ hủy chỉ xuất hiện trong phạm vi được cấp quyền. API tra cứu thanh toán của khách dùng cùng bộ lọc dữ liệu với chi tiết đơn.

- BE xác định người đặt từ phiên và đơn giá từ dịch vụ công khai. Dữ liệu đặt gồm mã dịch vụ, ngày dùng theo giờ Việt Nam, số khách, tên và điện thoại liên hệ, đơn giá khách đã xem và khóa đặt đơn. Giá và tổng là số nguyên VND. Catalog yêu cầu đơn giá khi tạo dịch vụ. Giá thiếu hoặc null không được đổi thành 0.
- Đơn **0 đồng** được xác nhận ngay khi còn đủ chỗ. Payment có trạng thái `NOT_REQUIRED`, số phải trả và đã nhận đều bằng 0, `expiresAt=null`. FE chuyển đến chi tiết đơn và hiện “Đã xác nhận · Miễn phí”.
- Đơn **có phí** bắt đầu ở `PENDING_PAYMENT / PENDING`. Hạn bằng thời điểm tạo trên BE cộng đúng 15 phút. Đến hạn, booking chuyển `EXPIRED`; payment đang chờ chuyển `FAILED`, còn `NEEDS_REVIEW` giữ nguyên số tiền và lịch sử. Hủy chỉ áp dụng khi booking và payment cùng đang chờ. Hủy lặp trả đơn đã hủy. Xác nhận tiền sau hạn không mở lại đơn.
- FE lưu khóa và nội dung của lần đặt chưa rõ kết quả trong sessionStorage của tab, theo tài khoản và dịch vụ. Khi tải lại, FE gửi lại nội dung đó trước khi kiểm tra giá và chỗ. BE so header `Idempotency-Key` với trường `idempotencyKey` và áp dụng unique theo chủ đơn + khóa. Cùng nội dung trả đơn hiện tại với hạn ban đầu. Khác nội dung trả 409. CORS cho phép header này cùng các header mặc định ở các origin local đã cấu hình.
- Giá đổi trả 409 `PRICE_CHANGED` với `meta.latestUnitPriceVnd`; thiếu chỗ trả 409 `INSUFFICIENT_CAPACITY` với `meta.remainingCapacity`. FE tải lại giá/chỗ để người dùng xác nhận. Khi chưa cấu hình chuyển khoản, `payment.transferInstructions=null`; trang thanh toán hiện thông báo và chỉ cho tra cứu trạng thái. SePay, webhook, nhận tiền và đối soát bên ngoài thuộc nhóm 8.

## Bảng dữ liệu và kiểm soát đồng thời

| Dữ liệu | Mục đích |
|---|---|
| catalog_servicereservation | Nguồn duy nhất tính số chỗ. Giữ ngày dùng, số khách, trạng thái đơn, hạn giữ. Bản ghi có trước nhóm 6 vẫn được tính theo quy tắc cũ |
| bookings_booking | Liên kết 1–1 tới reservation, FK chủ đơn, khóa yêu cầu và dấu kiểm nội dung. Lưu tên dịch vụ, địa điểm, giá và thông tin liên hệ ở thời điểm đặt |
| bookings_payment | Liên kết 1–1 tới đơn, mã thanh toán duy nhất, trạng thái và số đã nhận |
| bookings_bookingevent | Timeline và ghi chú nội bộ có cờ phạm vi hiển thị. Audit dùng bảng chung của module staff |

Tạo đơn khóa dòng chủ phiên cho idempotency, sau đó khóa dòng dịch vụ đã tồn tại kể cả ngày chưa có reservation. Trong cùng transaction, BE kiểm tra availability rồi tạo reservation, booking, payment và sự kiện đầu tiên. Cập nhật sức chứa của catalog cũng khóa dòng dịch vụ. Xác nhận khoản khớp khóa dịch vụ trước khi khóa đơn và kiểm tra hạn để tránh bán lại chỗ trong lúc lần xác nhận đầu còn đang commit.

Hủy, hết hạn và cập nhật trạng thái payment sử dụng khóa dòng booking. Số chỗ được tính từ trạng thái reservation, không có bộ đếm cộng trả. Giữ chỗ quá hạn ngừng chiếm chỗ ngay cả giữa hai lần chạy worker. Worker đọc từng lô với `skip_locked`. Quan hệ với chủ đơn, dịch vụ và lịch sử dùng PROTECT. Nhóm 6 không có API xóa đơn.

## Chạy trên Windows với Git Bash

Dùng ba terminal. Nếu BE hoặc FE đang chạy ở đúng cổng, dùng lại tiến trình đó. Môi trường local dùng PostgreSQL đã cấu hình trong BE và FE ở chế độ API.

**Terminal BE**

```bash
cd "/f/DATN CODE/BE"
./.venv/Scripts/python.exe manage.py migrate
./.venv/Scripts/python.exe manage.py runserver localhost:8000
```

**Terminal xử lý hết hạn**

```bash
cd "/f/DATN CODE/BE"
./.venv/Scripts/python.exe manage.py expire_bookings --watch
```

Bỏ `--watch` để quét một lần. Khi chạy liên tục, worker kiểm tra mỗi 5 giây và xử lý hết lô tồn. Đóng terminal sẽ dừng worker. Khi chạy lại, worker xử lý các đơn đã quá hạn.

**Terminal FE**

```bash
cd "/f/DATN CODE/FE"
npm run dev -- --host localhost --port 5173 --strictPort
```

## Kiểm tra thủ công

1. Ở tài khoản quản trị, chuẩn bị hai dịch vụ đang công khai với sức chứa 1 khách/ngày. Đặt giá một dịch vụ bằng 0 và dịch vụ còn lại bằng 120.000 đồng.
2. Dùng tài khoản thành viên chọn ngày mai, 1 khách, điền tên và số điện thoại hợp lệ. Với dịch vụ miễn phí, kiểm tra trang chi tiết xuất hiện ngay, tổng 0 đồng, trạng thái xác nhận, không có đồng hồ. Tải lại trang và tra cứu availability của ngày đó, số còn lại phải bằng 0.
3. Với dịch vụ có phí, tạo đơn, ghi lại mã và hạn. Khi thiếu cấu hình người thụ hưởng, trang hiện “Chưa cấu hình nhận chuyển khoản”. Khi đã cấu hình, đối chiếu QR theo [hướng dẫn nhóm 8](webhook-sepay.md). Bấm kiểm tra rồi tải lại. Mã và hạn giữ nguyên, payment vẫn đang chờ.
4. Admin hoặc nhân viên có STAFF_BOOKING mở `/admin/bookings`, tìm mã đơn và thêm ghi chú. Tại phiên khách mở chi tiết đơn và tra cứu thanh toán. Kiểm tra cả JSON trong Network, nội dung ghi chú và lý do nội bộ không xuất hiện.
5. Hủy đơn đang chờ bằng chức năng của khách hoặc hỗ trợ. Kiểm tra số chỗ trở lại 1, tải lại vẫn bằng 1. Với một đơn mới, đóng tab thay vì hủy, để worker chạy qua mốc 15 phút. Khi mở lại, đơn có trạng thái hết hạn.
6. Một thành viên khác không xem được ID đơn này. Nhân viên chỉ có STAFF_PAYMENT_VIEW không được ghi chú, hủy hoặc mở danh sách hỗ trợ.

Ca mất phản hồi sau khi commit, tranh chỗ và hết hạn trong khi đối soát được kiểm tra tự động trên database test. Để chạy lại tại BE dùng `./.venv/Scripts/python.exe manage.py test bookings qa.browser.AccountBrowserTest.test_booking_checkout_retry_and_free`. Bài kiểm tra trình duyệt dùng Chrome và Playwright của dự án, Vite test trên cổng 5175.

## Kết quả kiểm tra bàn giao

- Django system check đạt. `makemigrations --check --dry-run` và `migrate --check` đạt. PostgreSQL local đã áp dụng `bookings.0001_initial` và `catalog.0003_servicereservation_capacity_due_holds`.
- Lệnh `manage.py test accounts staff catalog feedback planning bookings qa.browser.AccountBrowserTest.test_booking_checkout_retry_and_free` đạt 60/60 trên database test tách biệt. Các test tạo kết nối PostgreSQL độc lập để tranh chỗ cuối, gửi trùng và xử lý đồng thời hủy, hết hạn, xác nhận. Một test giữ transaction xác nhận qua mốc hết hạn và kiểm tra khách tiếp theo không thể chiếm chỗ đó.
- Chrome đăng nhập qua FE, tạo đơn qua CORS, bỏ phản hồi sau khi POST thật đã thành công, tải lại và lấy đúng đơn. Đã kiểm tra nút đọc trạng thái, chuyển tới chi tiết đơn miễn phí, ghi chú của quản trị viên, khách hủy đơn và danh sách đơn sau refresh. Test quyền riêng tư còn kiểm tra nội dung JSON của các API khách.
- FE đạt `npm run typecheck`, 21/21 test với `npm test` và build production bằng `npm run build` với thư mục đầu ra tạm. Các ca hết hạn dùng thời điểm biên trong database test để kiểm tra worker. Thanh toán ngân hàng và webhook thật chờ nhóm 8.
- Khi bàn giao, FE chạy chế độ API trên localhost:5173, BE trên localhost:8000 và worker đang chạy `--watch`. Đã kiểm tra trang chủ trả 200, API danh sách bảo vệ bằng phiên trả 401 cho khách, và preflight cho origin FE trả cả X-CSRFToken lẫn Idempotency-Key.

## Bản đồ file

- `bookings/models.py`, `bookings/migrations/` và `catalog/migrations/0003_servicereservation_capacity_due_holds.py` định nghĩa dữ liệu và chỉ mục tìm giữ chỗ hết hạn.
- `bookings/serializers.py` kiểm tra dữ liệu vào và giới hạn trường trả về. `bookings/views.py`, `bookings/urls.py` và `triploom/urls.py` đăng ký quyền và chín thao tác.
- `bookings/services.py` xử lý tạo, đọc, hủy, hỗ trợ, xác nhận nội bộ và hết hạn. `bookings/management/commands/expire_bookings.py` là tiến trình quét. `triploom/settings.py` đăng ký ứng dụng và cho phép header CORS.
- `FE/src/features/bookings/pages/` quản lý lần đặt đang gửi, hiển thị đơn, hủy và hỗ trợ. `FE/src/features/payments/pages/PaymentQrPage.ts` và `PaymentResultPage.ts` đọc trạng thái từ máy chủ.
- `FE/src/api/contracts/booking.ts`, `common.ts` và `shared/components/StatusBadge.ts` biểu diễn hạn có thể null và trạng thái miễn phí. Các chỗ đọc hạn trong mock và trang chi tiết payment quản trị đã cập nhật kiểu tương ứng.
- `bookings/tests.py` kiểm tra API, quyền, JSON và cạnh tranh trên PostgreSQL. `qa/browser.py` kiểm tra FE thực qua Chrome. Danh sách hợp đồng nằm ở `FE/docs/api-contract.md`.
