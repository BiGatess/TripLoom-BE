# TripLoom · Backend local

[Lập lịch trình, tái tạo một ngày và chat Gemini — cấu hình, lệnh chạy và kiểm thử nhóm 7](docs/nhom-7-ai.md).

**Nhóm 6 · [Đặt dịch vụ, giữ chỗ, lệnh chạy worker và kiểm thử](docs/nhom-6.md).**

**Nhóm 4–5 — [Yêu thích, đánh giá, kiểm duyệt và lịch trình](docs/nhom-4-5.md).**

**Nhóm 3 — [Danh mục, địa điểm, dịch vụ và kiểm tra chỗ](docs/nhom-3.md).**

**Nhóm 2 — [Hướng dẫn quản lý và kích hoạt nhân viên](docs/nhom-2.md).** Phần dưới lưu lại cách chạy và bàn giao nhóm 1.

Backend dùng Python 3.12.10, Django 5.2.19 LTS, DRF 3.18.3 và PostgreSQL 18. Thư mục FE có repository Git riêng. BE và thư mục cha chưa có repository. Trước khi triển khai, BE và schema public của triploom_db đều trống. Trong hai thư mục dự án chưa tìm thấy thiết kế CSDL riêng. Model tài khoản được chốt trước migration đầu tiên dựa trên FE và nghiệp vụ nhóm 1.

## Chạy trên máy hiện tại

1. Mở `BE/.env` và tự điền mật khẩu ứng dụng Gmail vào `EMAIL_HOST_PASSWORD`. Địa chỉ gửi đã có ở `EMAIL_HOST_USER`. Khóa Django đã sinh riêng cho máy, cấu hình PostgreSQL đã điền và migration đã áp dụng. Giữ bí mật trong tệp này. Sau khi sửa cấu hình, khởi động lại BE.
2. Trong PowerShell thứ nhất chạy

   ```powershell
   cd 'F:\DATN CODE\BE'
   .\.venv\Scripts\python.exe manage.py runserver localhost:8000
   ```

3. Trong PowerShell thứ hai chạy

   ```powershell
   cd 'F:\DATN CODE\FE'
   npm.cmd run dev -- --host localhost --strictPort
   ```

4. Mở [trang đăng ký](http://localhost:5173/dang-ky) hoặc [trang hồ sơ](http://localhost:5173/ca-nhan/ho-so). Dùng cùng tên máy `localhost` cho hai tiến trình. Cổng Vite là 5173, preview là 4173. Django cho phép hai origin local đó gửi cookie. API gốc là `http://localhost:8000/api/v1`. Dừng từng tiến trình bằng Ctrl+C trong cửa sổ tương ứng.

Backend đọc cấu hình Gmail khi khởi động. Khi thiếu cấu hình, API gửi trả 503 trước khi tiêu hao hạn mức. Nếu vẫn thấy lỗi cũ sau khi cập nhật `BE/.env`, chạy `netstat -ano -p tcp` trong PowerShell và kiểm tra các dòng LISTENING trên cổng 8000. Trên Windows, hai tiến trình Django có thể cùng nghe địa chỉ này. Dừng bản cũ và giữ một backend đã nạp cấu hình mới trước khi gửi lại trên hồ sơ nhân viên. Trạng thái SENT xác nhận máy chủ thư đã nhận yêu cầu gửi; người nhận kiểm tra hộp thư để xác nhận giao nhận.

## Cài lại từ mã nguồn

Dùng Python 3.12, Node/npm phù hợp FE và một PostgreSQL đang chạy. Trên máy mới, tạo database UTF-8 `triploom_db` nếu chưa có (có thể dùng pgAdmin hoặc `createdb -h localhost -p 5432 -U postgres triploom_db`). Tài khoản PostgreSQL cần quyền tạo bảng trong database đó và quyền CREATEDB để chạy Django test.

```powershell
cd 'F:\DATN CODE\BE'
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
if (!(Test-Path .env)) { Copy-Item .env.example .env }
```

Trên máy mới, điền thông tin kết nối và một khóa Django ngẫu nhiên vào tệp vừa tạo. Có thể sinh và điền riêng dòng khóa trống bằng lệnh dưới đây. Lệnh giữ khóa đã có và không hiển thị giá trị khóa.

```powershell
.\.venv\Scripts\python.exe -c "from pathlib import Path; import re,secrets; p=Path('.env'); t=p.read_text(encoding='utf-8'); p.write_text(re.sub(r'(?m)^DJANGO_SECRET_KEY=$','DJANGO_SECRET_KEY='+secrets.token_urlsafe(56),t),encoding='utf-8')"
.\.venv\Scripts\python.exe manage.py check
.\.venv\Scripts\python.exe manage.py migrate
cd '..\FE'
npm.cmd ci
if (!(Test-Path .env)) { Copy-Item .env.example .env }
```

FE/.env dùng `VITE_DATA_SOURCE=api`, `VITE_API_BASE_URL=http://localhost:8000/api/v1`, `VITE_CSRF_COOKIE_NAME=csrftoken`, `VITE_CSRF_HEADER_NAME=X-CSRFToken`. Nếu có .env.local, kiểm tra giá trị ghi đè của Vite. Hai dự án đều đã loại .env khỏi Git. Thư mục .venv và cache Python nằm trong BE/.gitignore.

## Chức năng và bản đồ mã nguồn

[Bảng ánh xạ API](../FE/docs/api-contract.md) liệt kê đủ 72 thao tác của adapter tương ứng 75 tổ hợp HTTP. Nhóm 1 hoàn thành 12 tổ hợp trên 11 đường dẫn. Hai phương thức GET và PUT cùng dùng `/profile`. Kích hoạt nhân viên và lời mời của Admin được mô tả ở bản bàn giao nhóm 2.

| Muốn sửa | Mở file | Trách nhiệm |
|---|---|---|
| Cấu hình local | `triploom/settings.py`, `.env.example`, `requirements.txt` | Django, DRF, PostgreSQL, cookie, CORS, CSRF, SMTP và phiên bản dependency |
| Điểm chạy, đường dẫn | `manage.py`, `triploom/wsgi.py`, `triploom/urls.py`, `accounts/urls.py` | Chạy lệnh quản lý và ánh xạ đường dẫn FE |
| Tài khoản và lược đồ | `accounts/models.py`, `accounts/migrations/0001_initial.py`, `0002_session_revocation.py` | Custom User, challenge, quota và trigger thu hồi phiên |
| Kiểm tra đầu vào, trả hồ sơ | `accounts/serializers.py` | Kiểm tra trường, giới hạn độ dài, mật khẩu, số nguyên VND, dữ liệu trả cho FE |
| Nhận request và trả lỗi | `accounts/views.py`, `accounts/errors.py` | Session, cookie CSRF, deserialize request, HTTP status, lỗi theo trường |
| Đăng nhập và quyền | `accounts/access.py`, `accounts/services.py` | CSRF kể cả khách, kiểm tra quyền cổng quản trị, khóa chủ sở hữu khi sửa hồ sơ/mật khẩu |
| Mã email và gửi lại | `accounts/otp.py`, `accounts/mail.py` | Thời gian do BE tính, khóa giao dịch, kiểm tra mã, Gmail STARTTLS, timeout và lỗi thư |
| Mẫu email OTP | `accounts/templates/accounts/email/otp.html` và `otp.txt` | Sửa bố cục HTML và văn bản thuần tại đây. Tiêu đề, màu và hướng dẫn cho từng loại thư nằm trong `OTP_EMAILS` tại `accounts/mail.py`. Xem mẫu trên điện thoại cho [đăng ký](docs/mau-email-dang-ky.png), [quên mật khẩu](docs/mau-email-quen-mat-khau.png) và [kích hoạt nhân viên](docs/mau-email-kich-hoat.png). |
| Kiểm thử | `accounts/tests.py`, `qa/browser.py`, `requirements-browser.txt` | API, khóa đồng thời, SMTP lỗi và luồng Chrome qua Vite |
| Hợp đồng và khởi tạo FE | `FE/.env.example`, `FE/src/api/contracts/auth.ts`, `FE/src/features/auth/pages/AdminLoginPage.ts` | Chế độ API thật, trường login tùy chọn backoffice, kiểm tra quyền ngay trước lúc cấp phiên |
| Đích đăng nhập | `FE/src/features/auth/pages/LoginPage.ts` | Thành viên đăng nhập ở chế độ API được tới hồ sơ khi chưa yêu cầu URL cụ thể. Trang tổng quan phụ thuộc API lịch trình và booking ở các nhóm sau |
| Hiển thị OTP | `FE/src/config/constants.ts`, `FE/src/shared/components/EmailCodeForm.ts` | Thời hạn 2 phút, khóa gửi 5 phút, đồng bộ thời gian chờ khi tab khác vừa gửi |
| Kiểm thử FE | `FE/tests/otp.test.ts`, `FE/src/mocks/handlers/auth-handler.ts`, `FE/vitest.config.ts` | Đồng bộ quy tắc ở fixture, cô lập Vitest khỏi cấu hình API đang chạy |
| Tài liệu FE | `FE/docs/api-contract.md`, `FE/docs/screen-map.json`, `FE/README.md` | Kiểm kê endpoint, trạng thái màn hình, hướng dẫn chạy chung |

`api-adapter.ts`, `http-client.ts`, các service, trang đăng ký, quên mật khẩu và hồ sơ đã gửi/nhận đúng kiểu sau khi bật cấu hình. Router hiện gọi `GET /auth/session` mỗi lần mở trang. Django cấp cookie CSRF ngay cả cho khách, FE đọc cookie mới cho mỗi thao tác ghi. Session ID dùng cookie HttpOnly, SameSite=Lax. FE lấy email, vai trò, quyền và chủ sở hữu từ phiên BE.

## CSDL và các lựa chọn nghiệp vụ

| Bảng | Khóa, trường và ràng buộc | Vòng đời |
|---|---|---|
| accounts_user | PK UUID; email chữ thường unique; password là hash Django; full_name tối đa 150, display_name 80, phone 32 mặc định rỗng. role mặc định MEMBER, status ACTIVE, permissions là mảng rỗng, auth_version bắt đầu ở 1. category_ids là mảng chuỗi, budget là bigint nullable trong miền số nguyên an toàn của JS, party_size 1–50 mặc định 2, pace SLOW/MODERATE/FAST mặc định MODERATE. updated_at có múi giờ | Tạo sau verify REGISTER. Chỉ sửa hồ sơ của phiên hiện tại. Khóa bằng trạng thái, giữ bản ghi. Trigger tăng auth_version khi đổi quyền, vai trò hoặc trạng thái kể cả qua UPDATE SQL |
| accounts_otpbucket | PK email chuẩn hóa, sends 0–5 và last_sent_at nullable. Chỉ có một bộ đếm cho mọi mục đích của một email | Khóa hàng bằng SELECT FOR UPDATE. Mốc chặn tính từ lần thứ 5. Request bị từ chối giữ nguyên mốc. Sau khi khóa hết hạn số lượt hiệu dụng trở lại 0 |
| accounts_otpchallenge | FK tới bucket, unique (bucket, purpose); nonce UUID, digest HMAC với secret BE, expires_at, failures 0–5, used và delivery_failed mặc định false. Bản đăng ký dở lưu tên và hash mật khẩu. credential_tag liên kết mã reset với trạng thái xác thực khi cấp | Mỗi email/mục đích giữ bản mới nhất. Gửi lại ghi đè. Sau thành công xóa digest, hash mật khẩu dở và thông tin tạm. Xóa bucket sẽ cascade challenge. Nhóm 1 không có API xóa tài khoản hay bucket |
| django_session | Khóa phiên và index thời gian hết hạn của Django | Đăng xuất kết thúc phiên hiện tại. Đổi mật khẩu trong hồ sơ giữ phiên hiện tại; reset thu hồi mọi phiên. Khóa rồi mở lại hoặc đổi vai trò rồi đổi lại cũng buộc đăng nhập mới |

Email chuẩn hóa bằng trim và lowercase. Đăng ký email đã có trả 409. Tên hiển thị ban đầu lấy tối đa hai từ cuối của họ tên. Group 1 giữ ID danh mục sở thích dưới dạng mảng chuỗi duy nhất; nhóm 3 kiểm tra các ID mới thêm vào sở thích theo danh mục đang hoạt động. Avatar trả null. Các index PK, email unique và unique theo email/mục đích phục vụ các truy vấn của nhóm 1.

Mỗi mã có 6 chữ số, hiệu lực từ lúc cấp đến trước giây thứ 120. Thời điểm gửi sớm nhất là sau 60 giây. Lần thứ 5 chặn gửi thêm trong 300 giây; mã thứ 5 vẫn xác minh được trong 120 giây đầu. Nhập sai lần thứ 5 vô hiệu riêng mã đó. Đợt chưa đạt 5 lần tiếp tục cộng dồn theo email. Refresh chỉ đọc thời hạn. Đăng ký lại thay thế một biểu mẫu dở dang yêu cầu xác minh trong trình duyệt vừa nhập lại biểu mẫu để tránh người khác thay mật khẩu đang chờ.

Giao dịch lưu challenge và quota kết thúc trước SMTP. Lỗi SMTP sau khi đã giữ lượt vẫn tính lượt đó, đánh dấu lần phát hành bị lỗi và cho phép xin mã mới đúng hạn. Lỗi phản hồi muộn chỉ tác động đúng nonce. Email khôi phục dùng worker trong tiến trình với tối đa 2 tác vụ đang gửi và 8 tác vụ chờ hoặc đang gửi. API trả cùng một thông báo và cùng hình dạng trạng thái cho email đủ điều kiện và email lạ; lỗi gửi riêng của hộp thư được ghi chung theo mục đích. Worker không lưu OTP rõ vào cơ sở dữ liệu. Nếu tiến trình bị dừng đột ngột trước khi phát thư, người dùng có thể gửi lại theo hạn mức khi BE chạy lại.

## Kết quả đã kiểm tra

| Lệnh / môi trường | Kết quả |
|---|---|
| `manage.py migrate --noinput` trên triploom_db; `manage.py check`; `manage.py makemigrations --check --dry-run`; `python -m pip check` | Migration áp dụng thành công, system check 0 lỗi, model khớp migration, dependency hợp lệ |
| `manage.py test accounts qa.browser` | 14/14 đạt trên PostgreSQL test. Gồm 13 ca backend và 1 ca Chrome nhiều bước. Test runner tạo và thu hồi database test riêng |
| `npm.cmd run typecheck`, `npm.cmd test`, `npm.cmd run build` | TypeScript đạt; 21/21 ca trong 7 file đạt; Vite build thành công |
| HTTP tới cổng 5173/8000 trên máy | Tải FE 200. Session khách trả authenticated=false, user=null và đúng origin CORS. Login sai trả 401. Yêu cầu khôi phục khi thiếu mật khẩu SMTP trả 503 EMAIL_DELIVERY_FAILED |
| Chrome headless + Vite cổng 5175 + máy chủ Django test riêng | Đăng ký, refresh trang mã, xác minh, từ chối cổng quản trị, đăng nhập, cập nhật và đọc lại hồ sơ sau refresh, đổi mật khẩu, quên/đặt lại mật khẩu, đăng xuất và đăng nhập lại. Đọc lại bản ghi và kiểm tra hash trong PostgreSQL |

Hộp thư trong bộ nhớ chỉ sử dụng cho automated test. Chưa có kết quả Gmail giao thư tới hộp thư thật. Thử lỗi gửi dùng một exception có kiểm soát và kiểm tra cả quota, digest, tài khoản và khả năng gửi lại. Hai luồng gửi và hai luồng xác minh song song đều được kiểm tra bằng kết nối PostgreSQL độc lập.

Để chạy lại các kiểm thử, đóng các tiến trình test đang chạy, bảo đảm cổng 5175 trống, có Chrome và đã cài dependency FE. Từ thư mục BE chạy

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-browser.txt
.\.venv\Scripts\python.exe manage.py test accounts qa.browser
```

## Test thủ công bằng Gmail thật

| Thao tác | Kết quả mong đợi |
|---|---|
| Nhập họ tên “Nguyễn Minh Anh”, hộp thư bạn sở hữu và mật khẩu mới riêng có ít nhất 8 ký tự gồm chữ và số tại /dang-ky | Chuyển sang màn hình nhập mã. Trước khi xác minh, đăng nhập bằng mật khẩu đó bị từ chối |
| Refresh trang nhập mã; thử gửi lại ngay; nhập đúng mã Gmail trong 2 phút | Đồng hồ tiếp tục từ mốc cũ. Gửi lại phải chờ đủ 60 giây. Xác minh tạo MEMBER và mời đăng nhập. Dùng mã lần hai báo đã sử dụng |
| Đăng ký lại cùng email bằng chữ hoa/thường khác nhau | Email trùng nhận 409; số tài khoản giữ nguyên |
| Đăng nhập, mở /ca-nhan/ho-so, đổi tên hiển thị thành “Minh Anh”, đổi số điện thoại rồi refresh | Hồ sơ giữ giá trị vừa lưu. Mở trang đó ở cửa sổ riêng tư sẽ đi tới đăng nhập |
| Đăng nhập cùng tài khoản ở cửa sổ riêng tư. Đổi mật khẩu ở cửa sổ đầu bằng mật khẩu hiện tại và mật khẩu mới hợp lệ | Cửa sổ đầu vẫn dùng được. Refresh cửa sổ kia yêu cầu đăng nhập lại. Mật khẩu cũ bị từ chối |
| Sau thời gian chờ gửi, dùng /quen-mat-khau với email đã xác minh; thử thêm email khác chưa đăng ký | Hai form trả cùng thông báo. Nhập mã của tài khoản hợp lệ ở /quen-mat-khau/dat-lai và đặt mật khẩu mới. Các phiên cũ hết hiệu lực, đăng nhập lại bằng mật khẩu mới |
| Thử cổng /admin/login bằng MEMBER; sau đó vào hồ sơ khi chưa đăng nhập | Cổng quản trị từ chối trước khi cấp phiên. API /profile trả 401 khi chưa có phiên |
| Với một đăng ký thử khác, nhập 5 mã sai, hoặc chờ đủ 120 giây. Sau 60 giây gửi lại và thử mã trước | Mã sai hết lượt hoặc hết hạn bị từ chối. Chỉ mã mới đúng mục đích còn hiệu lực |
| Với cùng một email, gửi đủ 5 lần, cách nhau ít nhất 60 giây; ghi lại giờ lần thứ 5 và xin gửi tiếp | Mốc mở lại là 5 phút sau lần thứ 5. Gửi trong lúc chặn không đổi mốc. Có thể dùng mã thứ 5 trong 2 phút |
| Trong DevTools Network kiểm tra GET /auth/session và POST /auth/login. Thử gửi POST bỏ X-CSRFToken qua công cụ HTTP local | GET trả trạng thái phiên và có cookie CSRF. POST bỏ header bị 403. BE chỉ trả session cookie khi đăng nhập thành công |

Để tự tạo Admin local, dùng `manage.py createsuperuser` trong venv. Lệnh hỏi email, tên và mật khẩu tại terminal. Mời và kích hoạt nhân viên đã có từ nhóm 2. Dashboard thuộc nhóm sau.
