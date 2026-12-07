# TripLoom · Bàn giao nhóm 4–5

> Các mô tả provider chưa cấu hình bên dưới ghi nhận trạng thái bàn giao nhóm 5. Chức năng hiện tại dùng Gemini; xem [cấu hình, API và cách test nhóm 7](nhom-7-ai.md).

FE chạy ở http://localhost:5173, API ở http://localhost:8000/api/v1. Hai module dùng tài khoản, cookie phiên, CSRF, catalog và nhật ký của các nhóm trước. Đợt này có 7 tổ hợp phương thức/đường dẫn về phản hồi và 13 về lập chuyến đi. Bảng ánh xạ từng thao tác FE, endpoint, quyền và kiểu dữ liệu nằm trong [hợp đồng API](../../FE/docs/api-contract.md).

## Chức năng sử dụng được trên máy local

| Màn hình | Thao tác | Dữ liệu, quyền và kết quả |
|---|---|---|
| Chi tiết địa điểm, tìm kiếm, /yeu-thich | Thêm, bỏ và tải lại danh sách yêu thích | Phiên người dùng xác định chủ sở hữu. PUT lặp giữ một bản ghi, DELETE lặp vẫn trả isFavorite=false. Chỉ thêm địa điểm công khai. Nếu một mục đã thích bị ẩn, chủ sở hữu thấy mục không khả dụng và vẫn bỏ được |
| Chi tiết địa điểm và /danh-gia-cua-toi | Gửi, đọc, sửa đánh giá cá nhân | Mỗi cặp tài khoản–địa điểm có một đánh giá. Số sao 1–5, nhận xét 10–2000 ký tự sau khi trim. Tạo/sửa đưa về PENDING, xóa quyết định kiểm duyệt hiện hành, giữ lịch sử quyết định trong audit |
| /admin/reviews | Lọc, đọc và kiểm duyệt | Admin hoặc STAFF_REVIEW. Gửi status PUBLISHED hoặc HIDDEN, reason 5–500 ký tự và expectedUpdatedAt của bản vừa đọc. Nội dung, số sao, tác giả được bảo vệ. Phiên bản cũ trả 409 |
| Chi tiết và thẻ địa điểm | Xem điểm trung bình, tổng số và đánh giá công khai | Chỉ tính PUBLISHED trên địa điểm còn công khai. Không có đánh giá đủ điều kiện thì điểm là null và số lượng là 0. Khách không thấy lý do hoặc người kiểm duyệt |
| /lap-lich-trinh và /de-xuat | Nhập, mở lại tiêu chí, xem gợi ý | Đăng nhập. Ngày kết thúc do BE tính từ ngày đầu và số ngày (1–14). Số khách 1–50, ngân sách VND nguyên không âm. Nhịp độ SLOW/MODERATE/FAST. Danh mục sở thích phải đang hoạt động. Yêu cầu của tài khoản khác trả 404 |
| /lich-trinh/nhap/{id} và /lich-trinh/{id} | Đọc, thêm/sửa, đổi thứ tự, xóa hoạt động, áp dụng preview, lưu hoặc khôi phục | Chủ sở hữu. BE kiểm tra ngày, ID hoạt động, loại DESTINATION/REST_NOTE, giờ HH:mm, thời điểm kết thúc và giao nhau trong ngày. FE gửi expectedVersion. Khi đã có bản chính, các thao tác sửa chỉ ghi vào bản chỉnh sửa riêng |
| /lich-trinh-cua-toi | Lịch sử, tìm kiếm, sao chép và xóa | Chỉ liệt kê bản chính thức của người đăng nhập. Chi tiết có thể hiển thị các sửa đổi đang chờ lưu. Clone cấp ID mới cho lịch trình và hoạt động, dịch ngày theo newStartDate, trả bản sao đã lưu. DELETE trả 204 và ẩn bản ghi khỏi tra cứu |

### Ngân sách và gợi ý

Ngân sách là chi phí hoạt động tham quan cho cả đoàn trong cả chuyến. BE tự tạo mô tả phạm vi, không cộng vé máy bay, phòng nghỉ, ăn uống hay di chuyển ngoài danh mục. Địa điểm có giá null giữ chi phí chưa biết. Giá 0 là miễn phí. Giá theo đoàn bằng giá tham khảo trong catalog nhân số người. Với hoạt động REST_NOTE, người dùng có thể ghi ước tính cá nhân; số này không xác nhận giá dịch vụ hay thanh toán. Tổng chỉ cộng các chi phí đã biết, cờ hasUnknownCostItems báo các khoản còn thiếu.

Thuật toán gợi ý dùng dữ liệu PostgreSQL và quy tắc xếp hạng từ mock FE. Đà Nẵng và Hội An có thể kết hợp. Khu vực khác lọc theo khu vực đã nhập. Điểm ưu tiên xét đúng khu vực, danh mục sở thích, chi phí tối đa 40% ngân sách, và với nhịp SLOW xét nhóm biển/văn hóa theo slug. Kết quả giữ ID catalog và trả lý do phù hợp. Chức năng này hoạt động độc lập với nhà cung cấp AI.

### Hai thao tác phụ thuộc AI

- POST /trip-requests/{id}/generate-draft và POST /itineraries/{id}/days/{day}/regenerate-preview thực hiện kiểm tra đầu vào, quyền và dữ liệu đủ điều kiện trước khi yêu cầu provider. Với yêu cầu hợp lệ cần sinh nội dung, cấu hình hiện tại trả **503 AI_ERROR**. FE giữ tiêu chí, nội dung người dùng vừa nhập và hiển thị thông báo để thử lại. Khu vực chưa có địa điểm công khai sẽ hiển thị kết quả rỗng.
- Provider có hai phương thức generate và preview. Lời gọi được đặt ngoài transaction. Khi nhận kết quả, BE kiểm tra số ngày, cấu trúc và khung giờ của từng hoạt động, đối chiếu ID theo tập địa điểm được phép, tự cấp ID và tính giá từ catalog. Dữ liệu provider sai cấu trúc trả 502 AI_ERROR. Timeout trả 503. Hai request đồng thời với cùng tiêu chí/lựa chọn chỉ lưu một nháp còn hiệu lực.
- Bước preview chỉ ghi đề xuất riêng theo lịch trình, ngày và phiên bản. Apply so với đề xuất đang lưu trên BE, kiểm tra giá/tên/trạng thái địa điểm rồi dùng nội dung do BE lưu. Đề xuất đã áp dụng, bị thay thế hoặc khác phiên bản không thể áp dụng lại.
- Provider kiểm thử chỉ tồn tại trong bộ test. Trên máy local chưa cấu hình AI thật nên người dùng có thể tạo yêu cầu và xem gợi ý ngay. Để chạy lại toàn bộ nhánh thành công từ sinh nháp đến lưu, dùng bộ test bên dưới. Kết nối nhà cung cấp và thông tin xác thực thuộc nhóm 7.

## CSDL và vòng đời

| Bảng | Vai trò và ràng buộc |
|---|---|
| feedback_favorite | FK owner và destination; UNIQUE(owner, destination); giữ thời điểm thêm. FK địa điểm PROTECT |
| feedback_review | PK UUID; UNIQUE(owner, destination); CHECK số sao; CHECK trạng thái gắn với đủ trường quyết định. FK tác giả/địa điểm/người duyệt PROTECT. Index theo trạng thái/thời gian và địa điểm/trạng thái |
| staff_auditentry | Tái sử dụng bảng append-only. target_type=REVIEW, actor và giờ phía BE, trạng thái trước/sau, lý do đã xử lý theo quy tắc nhật ký chung |
| planning_triprequest và planning_triprequest_categories | PK UUID; FK owner; M2M danh mục sở thích; ngày bắt đầu, số ngày, số khách, ngân sách, nhịp độ và ghi chú. CHECK số ngày, số khách, budget và pace |
| planning_itinerary | PK UUID ổn định qua lần lưu đầu. FK request PROTECT, owner lấy qua request. Ngày, tiêu đề, version, days, pending_days, trạng thái nháp, hạn, dấu xóa và dấu nhận diện lần sinh. CHECK phiên bản và các tổ hợp trạng thái/hạn hợp lệ |
| planning_destinationreference | FK PROTECT đến lịch trình và địa điểm; UNIQUE(itinerary, destination). Giữ quan hệ với catalog kể cả khi hoạt động rời bản chỉnh sửa |
| planning_daypreview | UNIQUE(itinerary, day_number). Ghi phiên bản và snapshot đề xuất đã xác thực để đối chiếu khi apply |

Các ngày và hoạt động lưu dưới dạng snapshot JSON trong PostgreSQL để bản chính, bản đang sửa và nội dung đã xem trước có thể tách biệt. Lớp nghiệp vụ kiểm tra cấu trúc trước khi ghi. Mọi lần sửa kiểm tra chủ sở hữu trong truy vấn, khóa dòng lịch trình và kiểm tra phiên bản trong cùng transaction. Giá, tên địa điểm trên các hoạt động đã lưu là snapshot.

Nháp mới hết hạn sau 24 giờ, đọc hoặc sửa không gia hạn. Hết hạn trả 410. Bản chỉnh sửa của lịch trình đã lưu có 24 giờ từ lần sửa đầu tiên. Hết hạn, trang chi tiết trả lại bản chính và loại phiên bản chỉnh sửa cũ. Lưu chính thức mới thay nội dung trong lịch sử. Discard trên bản đã lưu bỏ phần sửa đang chờ; FE gửi phiên bản hiện tại. Với nháp chưa từng lưu, discard giữ trạng thái hiện có theo mock FE, không tạo bản chính. Có thể xóa nháp qua DELETE cùng expectedVersion. Nếu chưa lưu lần nào, nháp không xuất hiện trong lịch sử.

Xóa chỉ đánh dấu deleted_at và giữ ID, hoạt động, liên kết lịch sử. Khi có module hội thoại, trạng thái liên kết phải kiểm tra deleted_at; khi có booking, khóa ngoại tới lịch trình cần bảo vệ bản ghi lịch sử. Hiện chưa có bảng hội thoại thật để xác nhận luồng bỏ liên kết. Kiểm thử PostgreSQL đã xác nhận một bản ghi chiếm chỗ của catalog còn nguyên sau khi xóa lịch trình.

## Bản đồ file thay đổi

| Cần tìm | File và lý do |
|---|---|
| Cấu hình app, router, lỗi đường dẫn sai | BE/triploom/{settings,urls}.py, BE/accounts/errors.py |
| Yêu thích và đánh giá | BE/feedback/{models,serializers,services,views,urls}.py, migrations/0001_initial.py. Quyền quản trị dùng StaffModuleAccess có sẵn |
| Tích hợp với catalog | BE/catalog/{queries,serializers,views}.py. Truy vấn lấy thống kê công khai và cờ yêu thích theo phiên; chi tiết lấy đánh giá công khai và bản của người dùng |
| Model, hợp đồng và các endpoint lập lịch trình | BE/planning/{models,serializers,views,urls}.py, migrations/0001_initial.py |
| Gợi ý, tính chi phí, lớp giao tiếp AI | BE/planning/{recommendations,providers,generation}.py |
| Hạn 24 giờ, sửa/bỏ/lưu/sao chép/xóa | BE/planning/itineraries.py |
| Tích hợp FE | FE/src/api/contracts/{catalog,itinerary}.ts và api/adapters/{data-source,api-adapter}.ts. FE/src/features/reviews/pages/ReviewModerationPage.ts gửi phiên bản đã đọc; các trang yêu thích, đánh giá cá nhân và chi tiết địa điểm dùng adapter hiện có |
| Màn hình lập kế hoạch | FE/src/features/trip-planning/pages/{TripWizardPage,RecommendationsPage}.ts khôi phục tiêu chí từ API, dùng ngày local và lựa chọn catalog thật. FE/src/features/itineraries/itineraries.service.ts và pages/{ItineraryDetailPage,ItineraryHistoryPage}.ts gửi phiên bản, giữ trạng thái form, hiển thị giá catalog và cập nhật màn hình sau khi BE xác nhận |
| Kiểm thử, mock được chọn tường minh | BE/feedback/tests.py, BE/planning/tests.py, BE/qa/browser.py. FE/src/mocks/handlers/catalog-handler.ts và FE/tests/{favorites-reviews-chat,itinerary}.test.ts cập nhật hợp đồng phiên bản |
| Tra cứu API và màn hình | BE/README.md, FE/docs/{api-contract.md,screen-map.json} và tài liệu này |

## Test thủ công trên máy local

Dùng tài khoản MEMBER, một tài khoản Admin hoặc nhân viên ACTIVE chỉ có STAFF_REVIEW, và một địa điểm công khai thuộc danh mục ACTIVE. Có thể dùng cửa sổ riêng tư cho khách. Nếu catalog trống, tạo trước một danh mục và địa điểm theo [hướng dẫn nhóm 3](nhom-3.md). Nếu cần tạo Admin, dùng `manage.py createsuperuser` trong venv và nhập mật khẩu tại terminal.

1. Mở địa điểm bằng MEMBER, bấm Yêu thích, vào /yeu-thich rồi refresh. Kết quả là một thẻ địa điểm. Bỏ yêu thích rồi quay lại chi tiết, biểu tượng trái tim phải tắt.
2. Gửi đánh giá 4 sao với nội dung “Không gian yên tĩnh, dễ tham quan”. /danh-gia-cua-toi phải hiện Chờ duyệt. Mở cùng địa điểm ở cửa sổ khách, chưa thấy nhận xét này.
3. Trong /admin/reviews, người kiểm duyệt đọc đánh giá, chọn công khai, nhập “Nội dung phù hợp” rồi lưu. Refresh trang khách thấy nhận xét và điểm cập nhật. Sửa nhận xét từ tài khoản MEMBER, trang khách không còn thấy bản cũ. Để thử xung đột, mở hộp duyệt trước lúc tác giả sửa và bấm duyệt sau đó. API phải trả 409.
4. Vào /lap-lich-trinh, chọn khu vực có địa điểm thật, 2 ngày, 3 khách và ngân sách 600000 VND. Gửi yêu cầu, xem lý do gợi ý và chi phí nhóm. Nếu giá mỗi người là 50000, gợi ý phải hiện 150000. Refresh vẫn đọc lại đúng yêu cầu. Đăng nhập tài khoản khác rồi mở URL cũ, API trả 404.
5. Bấm tạo bằng AI. Với catalog phù hợp và provider chưa cấu hình, FE báo thiếu nhà cung cấp và cho thử lại. /lich-trinh-cua-toi không tự xuất hiện bản chính mới. Để kiểm tra luồng thành công gồm sửa, preview, apply, save, discard, clone, delete trên PostgreSQL riêng, chạy kịch bản Chrome dưới đây.

Từ BE chạy

```powershell
.\.venv\Scripts\python.exe manage.py migrate
.\.venv\Scripts\python.exe manage.py test feedback planning
.\.venv\Scripts\python.exe manage.py test qa.browser.AccountBrowserTest.test_favorites_and_review_pages qa.browser.AccountBrowserTest.test_planning_pages
```

Các kịch bản Chrome dùng Vite ở chế độ API trên localhost:5175 và Django live server với database test riêng. Bộ test tự tạo tài khoản và nội dung, sau đó thu hồi database test. Môi trường local dùng lại cấu hình PostgreSQL, Vite API, cookie và CSRF của nhóm trước. Nhóm này không có biến bí mật mới phải điền.

## Kết quả kiểm tra trên máy ngày 29/11/2026

| Kiểm tra đã chạy | Kết quả thực tế |
|---|---|
| `manage.py migrate --plan`, `manage.py migrate`, `showmigrations feedback planning` | Hai migration 0001_initial đã áp dụng vào triploom_db. Các migration trước được giữ nguyên |
| `manage.py check`, `makemigrations --check --dry-run`, `migrate --check`, `python -m pip check` | Django báo 0 lỗi, model khớp migration, không có migration chờ, dependency hợp lệ |
| `manage.py test accounts staff catalog feedback planning qa.browser` | **49/49 đạt**, gồm 5 kịch bản Chrome. 4 ca feedback và 7 ca planning kiểm tra nhiều nhánh qua API, transaction và ràng buộc PostgreSQL |
| Chạy lại `manage.py test feedback planning catalog qa.browser.AccountBrowserTest.test_favorites_and_review_pages qa.browser.AccountBrowserTest.test_planning_pages` sau chỉnh sửa cuối về lịch sử và hạn nháp | **21/21 đạt**. Lịch sử giữ nguyên ngày cập nhật của lần lưu chính thức trong lúc chỉnh nháp. Phiên bản trong danh sách khớp với chi tiết khi bản sửa đã hết hạn |
| Cạnh tranh trên nhiều kết nối PostgreSQL | Hai lượt thêm yêu thích/ghi đánh giá giữ đúng một bản ghi mỗi cặp. Tác giả sửa đồng thời với duyệt không làm công khai văn bản mới. Hai lượt sinh trùng trả cùng ID; hai người lưu cùng phiên bản chỉ có một lượt thành công |
| Chrome ở chế độ FE API | MEMBER thêm/bỏ yêu thích, ghi/sửa đánh giá; STAFF_REVIEW công khai, khách kiểm tra kết quả sau refresh. Wizard tạo yêu cầu, đọc lại gợi ý sau refresh, FE hiển thị lỗi AI chưa cấu hình. Với provider chỉ bật trong test, Chrome sinh nháp, lưu, sửa, refresh, khôi phục, preview, apply/save, xem lịch sử, clone và xóa |
| `npm.cmd run typecheck`, `npm.cmd test`, `npm.cmd run build -- --outDir "$env:TEMP\triploom-groups45-build"` | TypeScript đạt, Vitest **21/21** trong 7 file, Vite build thành công vào thư mục tạm |
| Kiểm tra local và dữ liệu | FE 5173 trả trang Vite. Trên BE 8000, khách gọi favorites, reviews/mine, admin/reviews, itineraries nhận JSON 401; ID sai định dạng nhận JSON 404; catalog công khai trả 200. Cả 6 model nghiệp vụ mới trong triploom_db có 0 bản ghi sau test |

Hai tiến trình local dùng cấu hình hiện có. Để khởi động lại ở terminal khi cần, xem [hướng dẫn chạy FE/BE](../README.md).
