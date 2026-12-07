# Nhóm 2 · Quản lý nhân viên TripLoom

Admin tạo lời mời, quản lý hồ sơ, phân quyền, khóa/mở tài khoản và xem nhật ký. Nhân viên dùng mã trong email để tự đặt mật khẩu. API chạy trên Django/DRF và PostgreSQL của nhóm 1. [Hợp đồng và bảng ánh xạ của toàn bộ FE](../../FE/docs/api-contract.md) có trạng thái của từng thao tác.

## Chạy và đăng nhập

Trên máy đã có `.venv`, dependency FE và database `triploom_db`. Migration nhóm 2 đã được áp dụng. Khi bàn giao, database local chưa có tài khoản Admin. Trong PowerShell, tạo Admin một lần nếu cần. Chọn email và nhập mật khẩu riêng ở lời nhắc của Django.

```powershell
cd 'F:\DATN CODE\BE'
.\.venv\Scripts\python.exe manage.py migrate
.\.venv\Scripts\python.exe manage.py createsuperuser
.\.venv\Scripts\python.exe manage.py runserver localhost:8000
```

Để gửi thư Gmail thật, tự điền `EMAIL_HOST_PASSWORD` trong `BE/.env` rồi khởi động lại Django. Địa chỉ gửi lấy từ `EMAIL_HOST_USER`. Khi mật khẩu ứng dụng còn trống, bạn vẫn có thể kiểm tra tạo hồ sơ, xử lý lỗi gửi, phân quyền, khóa/mở và nhật ký. Để test nhận mã thật, nhập địa chỉ hộp thư bạn chọn vào biểu mẫu mời nhân viên.

Trong cửa sổ PowerShell thứ hai chạy

```powershell
cd 'F:\DATN CODE\FE'
npm.cmd run dev -- --host localhost --strictPort
```

Mở [danh sách nhân viên](http://localhost:5173/admin/staff). FE dẫn tới cổng quản trị và quay về danh sách sau đăng nhập. Dùng đường dẫn này để đi thẳng vào chức năng nhóm 2. Trang dashboard tổng quan có API riêng thuộc nhóm 9. FE dùng `VITE_DATA_SOURCE=api` trong `.env`. [Hướng dẫn cài lại môi trường](../README.md) ghi các phiên bản và lệnh cài.

## Chín thao tác đã nối với FE

Tiền tố chung là `/api/v1`. Tất cả thao tác ghi đều kiểm tra CSRF.

| Phương thức và đường dẫn | Người dùng | Dữ liệu và kết quả |
|---|---|---|
| GET /admin/staff | Admin | Tìm theo tên, mã, email. Lọc theo trạng thái và mã quyền. Phân trang, mới nhất trước |
| GET /admin/staff/{id} | Admin | Trả hồ sơ, trạng thái thư, thời gian, quyền và phiên bản cập nhật |
| POST /admin/staff | Admin | Tạo tài khoản STAFF có mật khẩu chưa sử dụng được và hồ sơ INVITED. Trả 201 gồm staff và otpState |
| PUT /admin/staff/{id} | Admin | Họ tên, điện thoại, ghi chú, expectedUpdatedAt |
| PUT /admin/staff/{id}/permissions | Admin | Danh sách quyền thay thế, lý do và expectedUpdatedAt |
| POST /admin/staff/{id}/lock-state | Admin | LOCK hoặc UNLOCK, lý do và expectedUpdatedAt |
| POST /admin/staff/{id}/resend-activation | Admin | Gửi lại cho cùng lời mời. Đọc trạng thái mới của staff và otpState |
| POST /auth/staff/activate | Công khai | Email, mã 6 số, mật khẩu mới và xác nhận. Trả thông báo kích hoạt, sau đó nhân viên đăng nhập riêng |
| GET /admin/audit-logs | Admin | Sự kiện nhân sự, người thực hiện, lý do và tóm tắt trước/sau. Lọc theo đối tượng, từ khóa, khoảng ngày và phân trang |

Trang kích hoạt còn sử dụng hai API OTP có sẵn của nhóm 1 với purpose=STAFF_ACTIVATION. Gửi lại trên trang này chỉ gửi đến email gắn với lời mời đang ở trạng thái INVITED. Auditor ghi actor của phiên khi có. Nếu yêu cầu gửi lại đến từ khách, bản ghi hiển thị “Khách yêu cầu mã”, actorId rỗng. Sự kiện kích hoạt thành công ghi nhân viên vừa chứng minh quyền kiểm soát hộp thư.

## Quy tắc dữ liệu

- `accounts_user` giữ email chuẩn hóa duy nhất, UUID, hash mật khẩu, trạng thái, quyền và phiên bản bảo mật. Ràng buộc PostgreSQL kiểm tra năm mã quyền hợp lệ. Quyền STAFF_PAYMENT_VIEW chỉ cho phép phương thức đọc. Các API nhân sự và nhật ký đều dùng quyền Admin riêng.
- `staff_staffrecord` quan hệ một-một với User. Mã nhân viên do Admin nhập, chuẩn hóa chữ hoa, dài 3–30 ký tự, unique và có check định dạng. Quan hệ người mời được bảo vệ bằng PROTECT. created_at có index phục vụ danh sách. activated_at nullable lưu lần kích hoạt thành công, quyết định trạng thái sau mở khóa. Email và mã nhân viên bất biến qua API và có trigger bảo vệ trong PostgreSQL.
- `staff_auditentry` lưu UUID sự kiện, timestamp máy chủ, actor, đối tượng, hành động, lý do và tóm tắt trường nghiệp vụ. Index theo timestamp và theo loại/ID đối tượng/thời gian. API chỉ đọc. Trigger chặn UPDATE/DELETE bản ghi lịch sử. Nhật ký dùng tập trường cho phép; nội dung ghi chú, mật khẩu, hash, mã xác minh và cookie xác thực không được sao chép từ request vào nhật ký. Lý do được lọc mã 6 số và các cặp tên/giá trị thông tin xác thực thường gặp.
- Cập nhật dùng khóa hàng và so sánh expectedUpdatedAt với bản đã lưu. Một ghi đồng thời thắng, bản cũ nhận 409. Trigger của nhóm 1 đổi auth_version khi trạng thái hoặc tập quyền thực sự thay đổi. Khóa tài khoản cũng thu hồi mọi challenge hiện có của email. Mở khóa khôi phục ACTIVE nếu đã kích hoạt, ngược lại về INVITED và phải xin mã mới.
- Ba mục đích OTP dùng cùng bucket theo email, mỗi mục đích có challenge riêng. Hạn mã 120 giây, gửi cách nhau 60 giây, chờ 300 giây sau lần gửi thứ 5. Trang quản trị và trang kích hoạt cùng đọc mốc BE. SMTP chạy sau commit. Kết quả trả muộn được so nonce và trạng thái trước khi cập nhật hồ sơ để tránh ghi đè một lần khóa hoặc lần gửi mới.
- Khi tạo, lỗi cấu hình, lỗi SMTP hoặc đang vướng hạn mức vẫn để lại đúng một lời mời. Response 201 trả FAILED và otpState=null. Lặp POST tạo cùng email/mã nhận 409. Khi gửi lại riêng, thiếu cấu hình trả 503 và giữ nguyên lượt; lỗi kết nối sau khi đã cấp mã trả 503, vô hiệu mã và giữ lượt; 429 giữ nguyên thời điểm mở lại.

## Bản đồ file đã thay đổi

| File | Trách nhiệm |
|---|---|
| `staff/models.py`, `staff/migrations/0001_initial.py`, `0002_protect_identity_and_audit.py` | Hai bảng mới, quan hệ, index, ràng buộc, bảo vệ định danh và nhật ký |
| `staff/serializers.py`, `staff/queries.py` | Kiểm tra dữ liệu đầu vào, JSON theo contract, tìm kiếm, lọc ngày địa phương và phân trang |
| `staff/services.py` | Tạo lời mời, gửi và chốt kết quả thư, cập nhật cạnh tranh, kích hoạt, quyền, khóa/mở và ghi nhật ký cùng giao dịch |
| `staff/views.py`, `staff/urls.py`, `triploom/settings.py`, `triploom/urls.py` | Đăng ký app, chín thao tác HTTP và kiểm tra quyền |
| `accounts/models.py`, `accounts/migrations/0003_user_user_known_permissions.py`, `accounts/access.py` | Danh sách mã quyền, check tại DB, quyền Admin và lớp quyền dùng chung theo module |
| `accounts/otp.py`, `accounts/mail.py`, `accounts/views.py`, `accounts/serializers.py` | Tách bước cấp và tiêu thụ OTP để chia sẻ với giao dịch kích hoạt; chọn nội dung email; nhận purpose mới; trả staffCode trong phiên |
| `staff/tests.py`, `qa/browser.py` | API, phân quyền, cạnh tranh, thu hồi phiên/mã, lỗi SMTP và kịch bản trình duyệt |
| `FE/src/features/auth/pages/StaffActivatePage.ts` | Nhập email thật khi mở trang trực tiếp; đồng bộ trạng thái OTP đúng email đang nhập |
| `FE/src/features/staff/pages/StaffDetailPage.ts` | Giữ nút gửi lại ở trạng thái đang gửi khi đồng hồ cập nhật trong lúc chờ SMTP |
| `FE/docs/api-contract.md`, `FE/docs/screen-map.json`, `BE/README.md` | Bảng endpoint, trạng thái màn hình và hướng dẫn bàn giao |

Các API adapter, types và service nhân viên đã khớp contract. Lớp quyền module đã được kiểm tra qua DRF với đủ 25 cặp quyền được cấp/quyền yêu cầu, cùng ca nhân viên xem thanh toán thử ghi. Việc áp dụng lớp này vào từng API địa điểm, dịch vụ, booking, đánh giá, thanh toán đi cùng nhóm triển khai API tương ứng.

## Thử thủ công

1. Đăng nhập Admin từ URL danh sách nhân viên ở trên. Chọn **Thêm nhân viên**, nhập mã `NV-TEST01`, tên “Nguyễn Minh An”, một email bạn kiểm soát và quyền xem thanh toán. Sau khi lưu, kiểm tra trạng thái **Chờ kích hoạt**, kết quả gửi và người mời. Tìm theo mã/email, lọc INVITED và quyền xem thanh toán. Tạo lại cùng mã hoặc email phải hiện lỗi trùng.
2. Nếu SMTP chưa cấu hình, kiểm tra vẫn có đúng một hồ sơ và nhật ký lỗi gửi. Sau khi điền cấu hình và khởi động lại Django, dùng **Gửi lại mã** trên chính hồ sơ. Refresh vẫn giữ thời gian chờ. Mã thuộc email nhận thư đó.
3. Mở [trang kích hoạt](http://localhost:5173/kich-hoat-nhan-vien) ở cửa sổ riêng tư. Nhập email nhân viên, mã mới nhất và mật khẩu riêng ít nhất 8 ký tự có chữ và số. Đúng mã trong 2 phút sẽ hiện **Kích hoạt thành công**. Dùng lại mã bị từ chối. Tải lại hồ sơ phía Admin sẽ thấy ACTIVE.
4. Đăng nhập cửa sổ riêng tư bằng mật khẩu nhân viên, mở URL danh sách nhân viên hoặc nhật ký. FE hiển thị từ chối; gọi trực tiếp API quản lý với cookie nhân viên nhận 403. Khách chưa đăng nhập gọi GET nhận 401.
5. Trong cửa sổ Admin, mở hồ sơ ở hai tab. Tab A sửa tên/điện thoại/ghi chú. Tab B lưu bản cũ nhận 409. Tải lại tab B để thấy dữ liệu mới. Đổi nhóm quyền với lý do “Phân công kiểm duyệt”. Refresh cửa sổ nhân viên sẽ phải đăng nhập lại; phiên mới chỉ có nhóm quyền vừa lưu.
6. Với tài khoản đã kích hoạt, thử khóa, đăng nhập, rồi mở khóa. Khi khóa, phiên cũ mất hiệu lực. Sau mở, trạng thái về ACTIVE và nhân viên có thể đăng nhập bằng mật khẩu đã đặt. Với một lời mời khác chưa kích hoạt, khóa rồi mở phải về INVITED. Mã cũ bị từ chối, cần gửi lại theo thời hạn.
7. Chọn **Xem nhật ký** từ hồ sơ. Kiểm tra actor, lý do, thứ tự, chi tiết trước/sau; đổi bộ lọc ngày hoặc đối tượng để đối chiếu. Thử lý do dưới 5 hoặc trên 500 ký tự khi đổi quyền/khóa sẽ gặp lỗi xác thực đầu vào.

## Kiểm thử và phạm vi xác minh

| Kiểm tra đã chạy | Kết quả bàn giao |
|---|---|
| Django system check, kiểm tra chênh lệch migration, showmigrations | 0 lỗi, model khớp migration. accounts.0003 và staff.0001–0002 đã áp dụng trên triploom_db |
| `manage.py test accounts staff qa.browser` | **27/27 đạt** trong 99 giây, gồm 13 ca tài khoản nhóm 1, 12 ca backend nhân sự và 2 ca Chrome |
| Chrome qua Vite và Django | Admin tạo lời mời khi lỗi cấu hình thư, gửi lại từ hồ sơ, nhân viên kích hoạt từ cửa sổ riêng, truy cập chức năng Admin bị chặn. Admin sửa hồ sơ, đổi quyền, khóa/mở và mở chi tiết nhật ký. Phiên nhân viên cũ phải đăng nhập lại |
| Typecheck, Vitest, Vite build | TypeScript đạt, **21/21 test FE đạt**, build thành công |
| Database local sau test | 0 Admin, 0 hồ sơ nhân viên, 0 sự kiện nhân sự. Các dữ liệu thử đã nằm trong database test riêng |

Các lệnh backend chạy trong `BE` bằng Python của venv; kiểm thử trình duyệt dùng dependency từ `requirements-browser.txt`, Chrome và Vite ở cổng 5175. Test runner dùng database PostgreSQL test riêng. Tài khoản và email QA chỉ tồn tại trong môi trường test.

```powershell
.\.venv\Scripts\python.exe manage.py check
.\.venv\Scripts\python.exe manage.py makemigrations --check --dry-run
.\.venv\Scripts\python.exe manage.py showmigrations accounts staff
.\.venv\Scripts\python.exe manage.py test accounts staff qa.browser
```

FE chạy `npm.cmd run typecheck`, `npm.cmd test` và `npm.cmd run build` trong `FE`. Luồng Chrome gửi tới hộp thư trong bộ nhớ; chưa xác minh giao thư Gmail thật đến địa chỉ người dùng chỉ định.
