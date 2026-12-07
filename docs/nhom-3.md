# Nhóm 3 · Danh mục, địa điểm và dịch vụ

TripLoom dùng Django session, CSRF và PostgreSQL cho cả 16 thao tác của nhóm này. API gốc là `http://localhost:8000/api/v1`, FE là `http://localhost:5173`. Tên đường dẫn bên dưới tính từ API gốc và không có dấu gạch chéo ở cuối. Bảng theo từng phương thức, thao tác adapter, quyền, kiểu request và response nằm trong [hợp đồng API](../../FE/docs/api-contract.md).

## Hợp đồng và phân quyền

| Thao tác trên màn hình | API | Quyền và kết quả |
|---|---|---|
| Tạo và chọn thành phố | GET /admin/cities · POST /admin/cities | Admin. POST nhận tên trong `name` (2–100 ký tự). Tên trùng trả 409 |
| Chọn danh mục, xem danh sách quản trị | GET /categories | Khách xem danh mục ACTIVE và số địa điểm công khai. Admin gửi `include_hidden=true` để xem tất cả và đếm cả địa điểm ẩn |
| Thêm, sửa hoặc ẩn/hiện danh mục | POST /admin/categories · PUT /admin/categories/{id} | Admin. Nhận city, name, description, status. Trả Category |
| Khám phá, tìm kiếm, quản trị địa điểm | GET /destinations | Công khai khi cả địa điểm và danh mục ACTIVE. Dữ liệu ẩn cần Admin hoặc STAFF_DESTINATION |
| Xem chi tiết, mở form địa điểm | GET /destinations/{id} | Cùng chính sách với danh sách. Trả destination và services. Đọc địa điểm theo quyền nhân viên không cấp quyền đọc dịch vụ ẩn |
| Thêm/sửa địa điểm | POST /admin/destinations · PUT /admin/destinations/{id} | Admin hoặc STAFF_DESTINATION. Nhận UpsertDestinationRequest, trả Destination |
| Ẩn/hiện địa điểm | PATCH /admin/destinations/{id}/status | Admin hoặc STAFF_DESTINATION. Nhận status và expectedVersion từ FE |
| Duyệt và quản trị dịch vụ | GET /services · GET /services/{id} | Khách chỉ thấy dịch vụ, địa điểm, danh mục đều ACTIVE. Dữ liệu ẩn cần Admin hoặc STAFF_SERVICE |
| Kiểm tra ngày còn chỗ | GET /services/{id}/availability?service_date=YYYY-MM-DD | Chỉ dịch vụ công khai. Trả ngày, sức chứa, khách đã chiếm chỗ, chỗ còn lại, đơn giá và available |
| Thêm/sửa dịch vụ | POST /admin/services · PUT /admin/services/{id} | Admin hoặc STAFF_SERVICE. Nhận UpsertServiceRequest, trả TravelService |
| Ẩn/hiện dịch vụ | PATCH /admin/services/{id}/status | Admin hoặc STAFF_SERVICE. Nhận status và expectedVersion từ FE |

- Gửi `include_hidden=true` cần phiên và đúng quyền của loại tài nguyên. Thiếu phiên trả 401, thiếu quyền trả 403. GET theo ID công khai trả 404 cho dữ liệu ẩn hoặc không tồn tại. Bộ lọc `status=HIDDEN` chỉ thu hẹp tập bản ghi đã được phép đọc.
- Các danh sách nhận `query`, `page` từ 1 và `page_size` từ 1–100. Mặc định 20 cho danh mục, 10 cho địa điểm và dịch vụ. Kết quả sắp theo tên rồi ID. Trang vượt trang cuối trả về trang cuối như danh sách nhân viên. Response có `items, total, page, pageSize, totalPages`.
- Địa điểm lọc theo `region` (tên hoặc slug vùng), `category_id` (ID hoặc slug danh mục), `status`. Dịch vụ lọc theo `destination_id`, `status`. Tìm kiếm địa điểm theo mã, tên, mô tả, vùng. Dịch vụ theo mã, tên hoặc tên địa điểm.
- POST thành công trả 201, PUT/PATCH thành công trả 200. Tạo mới do BE cấp ID và phiên bản 1. PUT địa điểm/dịch vụ cần `expectedVersion`. PATCH vẫn nhận request cũ chỉ có `status`. FE gửi phiên bản cho cả hai. PostgreSQL khóa đối tượng khi sửa, kiểm tra phiên bản, tăng phiên bản và ghi audit trong cùng transaction. Hai lần sửa cùng bản cũ chỉ có một lần thành công. Bản còn lại nhận 409 và cần tải lại. Danh mục dùng PUT theo hợp đồng riêng, chưa có trường phiên bản.
- Request sai trường, giá trị hoặc liên kết trả 400 với `code, message, field_errors, meta`. Tên danh mục trùng trong cùng thành phố trả 409. Giá VND là số nguyên trong miền an toàn của JavaScript. Giá tham khảo địa điểm cho phép null (chưa có thông tin) và 0 (miễn phí). Giá dịch vụ bắt buộc, sức chứa là số nguyên từ 1.
- Một ảnh chính, tối đa bốn ảnh bổ sung. BE nhận đường dẫn nội bộ dưới /images/, URL HTTP(S), hoặc dữ liệu ảnh base64 tối đa 12 MiB mỗi ảnh. Với ảnh tải lên, BE kiểm tra định dạng, giới hạn 24 triệu pixel cho ảnh raster và chỉ nhận SVG tĩnh theo danh sách phần tử cho phép. URL từ xa là tham chiếu do trình duyệt tải. Màn hình chi tiết nhận bộ ảnh đầy đủ.
- Sở thích hồ sơ chỉ thêm được ID danh mục đang hoạt động. Người dùng có thể giữ lại hoặc bỏ ID cũ trong hồ sơ. Khi sửa địa điểm hoặc dịch vụ, người có quyền được giữ liên kết cha cũ dù cha đang ẩn. Liên kết mới yêu cầu cha công khai.
- Màn hình đọc và ghi theo cấu hình `VITE_DATA_SOURCE=api`. Các thẻ danh mục và địa điểm nổi bật ở trang chủ lấy từ API. Gợi ý theo tháng là nội dung biên tập sẵn của FE, liên kết tìm theo tên trong dữ liệu công khai. Trường đánh giá và yêu thích trong chi tiết hiện trả tập rỗng, null hoặc false theo kiểu FE cho đến nhóm 4.

## Dữ liệu và lịch sử

| Bảng | Trường và ràng buộc chính | Quan hệ và truy vấn |
|---|---|---|
| catalog_category | ID CAT + UUID; code_number duy nhất; FK city PROTECT; name 2–80, duy nhất trong thành phố không phân biệt hoa thường; description 5–400; slug duy nhất; status ACTIVE/HIDDEN, mặc định ACTIVE; updated_at | Slug tạo một lần, giữ qua đổi tên. Hai tên khác nhau chuẩn hóa thành cùng slug được cấp slug riêng |
| catalog_destination | ID DN + UUID; name 2–150, region tối đa 100, address 5–500, description 10–20000; giá tham khảo bigint nullable; giờ mở cửa tối đa 200; ảnh chính, mảng ảnh phụ; trạng thái, version từ 1, updated_at | FK category PROTECT. Index region_slug, FK và (status, name, id) |
| catalog_travelservice | ID SV + UUID; name 3–150, description 10–20000, loại dịch vụ tối đa 120; giá bigint bắt buộc, max_daily_capacity dương; ảnh, trạng thái, phiên bản như địa điểm | FK destination PROTECT. Index FK và (status, name, id). Cho phép trùng tên địa điểm/dịch vụ |
| catalog_servicereservation | ID UUID; service_date, guest_count dương, status thuộc 4 trạng thái. PENDING_PAYMENT cần expires_at | FK service PROTECT. Index (service_id, service_date, status). Đây là phần dữ liệu tối thiểu để tính sức chứa |
| staff_auditentry | target_type=CATALOG, target_id, actor, timestamp, tên hành động, tóm tắt trước/sau | Dùng bảng và API nhật ký của nhóm 2. Bản ghi chỉ đọc. Log không lưu dữ liệu ảnh, mô tả tự do, mã xác minh hoặc thông tin phiên |

Ẩn cha làm các bản ghi con mất hiệu lực công khai ngay lần đọc kế tiếp. Trạng thái riêng, ID, các liên kết và bản ghi giữ chỗ vẫn còn. Hiện lại cha chỉ khôi phục các con vốn ACTIVE. API nhóm 3 không có thao tác xóa. Khi thêm bảng lịch trình hoặc đơn hàng, dùng FK bảo vệ đối tượng đã tham chiếu và lưu snapshot giá/nội dung theo nghiệp vụ của nhóm tương ứng. Migration 0001 của catalog chỉ thêm bốn bảng catalog, index và constraint.

## Tính sức chứa cho một ngày

BE đọc giá, sức chứa, trạng thái công khai và số khách trong một truy vấn PostgreSQL. Tổng số khách gồm đơn CONFIRMED và giữ chỗ PENDING_PAYMENT có `expires_at > thời gian của PostgreSQL` vào đúng ngày và đúng dịch vụ. CANCELLED, EXPIRED và giữ chỗ quá hạn đều đóng góp 0. Số còn lại bằng giá trị lớn hơn giữa 0 và sức chứa trừ tổng khách. Ngày đã qua theo giờ Việt Nam hoặc ngày hết chỗ có `available=false`. Giảm sức chứa xuống dưới số đã chiếm trong bất kỳ ngày nào từ hôm nay trở đi trả 409.

Ví dụ kiểm thử với sức chứa 10, có 3 khách xác nhận và 2 khách đang giữ chỗ còn hạn trong cùng ngày. Một giữ chỗ 4 khách vừa quá hạn được bỏ khỏi phép cộng ngay cả trước khi tiến trình hết hạn chạy. API trả `bookedGuests=5`, `remainingCapacity=5` và `available=true`. Hạ sức chứa dưới số đã chiếm ở một ngày tương lai sẽ bị từ chối.

Nhóm 6 sẽ tạo/cập nhật đúng một bản ghi chiếm chỗ cho mỗi booking trong cùng transaction, bổ sung liên kết booking duy nhất và khóa dòng TravelService trước khi kiểm tra hoặc ghi giữ chỗ. API availability chỉ đọc. Người dùng đang xem chỗ chưa tạo giữ chỗ. Kiểm thử nhóm 3 tạo các trạng thái giữ chỗ trong database test. Bản bàn giao chưa có quy trình đặt dịch vụ hoặc thanh toán thật.

## Bản đồ file

| Phần cần sửa | File so với gốc dự án |
|---|---|
| Model, FK, constraint, index | BE/catalog/models.py, BE/catalog/migrations/0001_initial.py |
| Quy tắc request/response và ảnh | BE/catalog/serializers.py, BE/catalog/images.py, BE/requirements.txt |
| Phạm vi đọc, tìm kiếm, phân trang, sức chứa | BE/catalog/queries.py |
| Tạo/sửa, kiểm tra cha, xung đột, audit | BE/catalog/services.py, BE/staff/audit.py. BE/staff/services.py dùng chung hàm ghi nhật ký |
| Phân quyền, URL và cấu hình Django | BE/accounts/access.py, BE/catalog/views.py, BE/catalog/urls.py, BE/triploom/settings.py, BE/triploom/urls.py |
| Kiểm tra sở thích danh mục | BE/accounts/services.py, BE/accounts/tests.py |
| Kiểm thử PostgreSQL và trình duyệt | BE/catalog/tests.py, BE/qa/browser.py |
| Gửi phiên bản lúc ẩn/hiện | FE/src/api/adapters/{data-source,api-adapter}.ts, FE/src/features/admin-catalog/admin-catalog.service.ts, FE/src/mocks/handlers/catalog-handler.ts |
| Trang danh sách, form sửa và giữ liên kết cha | FE/src/features/admin-catalog/pages/{CategoriesPage,AdminDestinationsPage,DestinationFormPage,AdminServicesPage,ServiceFormPage}.ts |
| Khám phá, lọc, danh mục công khai | FE/src/features/destinations/destinations.service.ts, FE/src/features/destinations/pages/{HomePage,DestinationSearchPage}.ts, FE/src/shared/components/SiteChrome.ts |
| Chi tiết, ngày sử dụng, chờ kết quả đúng ngày trước khi tiếp tục | FE/src/features/services/pages/ServiceDetailPage.ts. Trang DestinationDetailPage dùng adapter chi tiết hiện có |
| Tài liệu và trạng thái màn hình | BE/README.md, FE/README.md, FE/docs/api-contract.md, FE/docs/screen-map.json, tài liệu này |

## Chạy local và test thủ công

Nhóm 3 dùng lại cấu hình PostgreSQL và session đã có. Cần Chrome cho kiểm thử trình duyệt. Cài đặt trên máy mới theo [hướng dẫn backend](../README.md). Trong PowerShell tại thư mục BE chạy

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe manage.py migrate
.\.venv\Scripts\python.exe manage.py runserver localhost:8000
```

Tại thư mục FE chạy `npm.cmd run dev -- --host localhost --port 5173 --strictPort`. Dùng cùng hostname localhost cho cả hai. Nếu đang có tiến trình nghe 5173/8000, dùng tiến trình hiện tại. Trên máy chưa có Admin, chạy `.\.venv\Scripts\python.exe manage.py createsuperuser` từ BE và nhập mật khẩu riêng tại terminal. Sử dụng trực tiếp đường dẫn quản trị danh mục sau khi đăng nhập. Dashboard tổng hợp thuộc nhóm 9.

| Bước | Thao tác và kết quả mong đợi |
|---|---|
| 1 | Với Admin, mở /admin/categories. Tạo “Di sản” với mô tả “Danh mục di sản”, trạng thái hoạt động. Refresh thấy bản ghi. Thử tạo “DI SẢN” nhận thông báo trùng |
| 2 | Tại /admin/destinations/new chọn danh mục vừa tạo, nhập “Vườn Huế”, địa chỉ “Số 12 đường làng”, mô tả “Vườn cây cạnh đình làng”. Lưu với ô giá trống. Mở chi tiết thấy chưa có thông tin giá. Sửa thành 0, refresh thấy miễn phí |
| 3 | Tại /admin/services/new, chọn Vườn Huế, nhập “Tour vườn”, mô tả “Tham quan cùng hướng dẫn viên”, giá 50000 và sức chứa 8. Mở cửa sổ riêng tư tại /dia-diem, lọc tên và danh mục, vào chi tiết địa điểm rồi bấm dịch vụ. Chọn ngày mai. Nếu chưa có bản ghi giữ chỗ, kết quả là 8/8 |
| 4 | Mở hai tab sửa cùng dịch vụ. Tab A lưu giá 60000. Tab B lưu giá 55000 với phiên bản cũ, nhận 409. Tải lại tab B thấy 60000 |
| 5 | Ẩn dịch vụ. Khách refresh URL chi tiết đã mở sẽ thấy 404. Hiện dịch vụ rồi ẩn danh mục. Khách không còn thấy cả địa điểm và dịch vụ. Hiện danh mục để thấy lại đúng các ID cũ |
| 6 | Đăng nhập riêng với nhân viên ACTIVE chỉ có STAFF_DESTINATION, rồi nhân viên chỉ có STAFF_SERVICE. Mỗi tài khoản sửa được loại của mình. Form vẫn đọc được cha công khai. Dùng tài khoản khách hoặc nhân viên trái quyền gửi include_hidden=true nhận 401 hoặc 403. Kiểm tra danh mục ẩn chỉ bằng Admin |
| 7 | Admin mở /admin/audit-logs, lọc loại CATALOG hoặc mã vừa tạo. Kiểm tra actor, thời gian máy chủ và thay đổi trạng thái/phiên bản. Để xem số chỗ trừ đúng theo hạn giữ chỗ, chạy test catalog trên database test riêng |

Không cần cấu hình AI, SePay hoặc Gmail để chạy các chức năng catalog. Database local được giữ riêng với database Django test. Dữ liệu của các kịch bản trên Chrome được tạo và thu hồi cùng database test.

## Chạy lại kiểm thử

Tại BE, cài `requirements-browser.txt` trong venv nếu cần rồi chạy các lệnh sau. Django tạo database PostgreSQL test riêng. Bộ Chrome tự khởi động Vite trên 5175 và máy chủ Django test trên một cổng riêng.

```powershell
.\.venv\Scripts\python.exe manage.py check
.\.venv\Scripts\python.exe manage.py makemigrations --check --dry-run
.\.venv\Scripts\python.exe manage.py migrate --check
.\.venv\Scripts\python.exe manage.py test accounts staff catalog qa.browser
.\.venv\Scripts\python.exe -m pip check
```

Tại FE, chạy

```powershell
npm.cmd run typecheck
npm.cmd test
npm.cmd run build -- --outDir "$env:TEMP\triploom-group3-build"
```

Lệnh build ghi sản phẩm vào thư mục tạm. Để dừng các tiến trình local chạy nền, xem PID đang nghe cổng bằng `Get-NetTCPConnection -State Listen -LocalPort 5173,8000 | Select-Object LocalPort,OwningProcess`, đối chiếu đúng tiến trình Vite/Django của TripLoom trong Task Manager rồi dừng. Khi tự chạy trong terminal có thể dùng Ctrl+C.

## Kết quả bàn giao ngày 29/11/2026

| Kiểm tra thực tế | Kết quả |
|---|---|
| `manage.py migrate --plan`, `manage.py migrate catalog`, `manage.py showmigrations catalog` trên triploom_db | Áp dụng catalog.0001_initial thành công. Bốn bảng catalog có 0 bản ghi sau kiểm thử |
| `manage.py check`, `makemigrations --check --dry-run`, `migrate --check`, `pip check` | 0 lỗi system check, không có migration thiếu hoặc chờ áp dụng, các dependency tương thích |
| `manage.py test accounts staff catalog qa.browser` | 36/36 đạt trong 117 giây trên PostgreSQL. Gồm 13 ca tài khoản, 12 ca nhân sự, 8 ca catalog và 3 kịch bản Chrome. Test runner đã thu hồi database test |
| Kịch bản Chrome nhóm 3 với Vite ở chế độ API | Admin tạo danh mục, thêm/sửa địa điểm và dịch vụ. Khách bấm danh mục từ trang chủ, tìm địa điểm, xem dịch vụ, đổi ngày, refresh vẫn thấy còn 5/8 chỗ. Admin ẩn rồi hiện lại dịch vụ, khách thấy 404 rồi xem lại được. PostgreSQL lưu giá và phiên bản đã sửa |
| FE `npm.cmd run typecheck`, `npm.cmd test`, `npm.cmd run build -- --outDir "$env:TEMP\triploom-group3-build"` | TypeScript đạt, 21/21 test trong 7 file đạt, Vite build thành công |
| Local 5173/8000 sau khi bật FE và BE | Chrome thấy trang chủ và trang khám phá trống đúng với dữ liệu thật. Truy cập quản trị chuyển tới đăng nhập. Ba API danh sách trả total=0 và đúng origin CORS. triploom_db chưa có Admin ACTIVE |

## Danh mục theo thành phố

Mở `/admin/categories`, bấm **Thêm danh mục**, nhập thành phố, tên danh mục và mô tả rồi bấm **Lưu danh mục**. Cùng thao tác lưu sẽ tạo thành phố mới hoặc dùng lại thành phố đã có. Với danh mục cũ chưa gán, mở **Chỉnh sửa** rồi nhập thành phố. Tại `/admin/destinations/new` chỉ các cặp thành phố và danh mục đủ điều kiện mới dùng được. Trên `/dia-diem`, chọn thành phố để lọc nhanh danh mục và kết quả.

Migration `catalog/0002_city_categories.py` bổ sung FK đến City với PROTECT và mã hiển thị do sequence PostgreSQL cấp. Khóa chính và các tham chiếu cũ giữ nguyên. Danh mục cũ có địa điểm cùng một thành phố được gán tự động. Các mục chưa xác định chỉ có trong danh sách quản trị danh mục và cần Admin gán trước khi thêm địa điểm.
