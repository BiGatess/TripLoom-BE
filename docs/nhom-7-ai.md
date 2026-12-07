# Nhóm 7 · Lịch trình và chat Gemini

## Chạy local

Dùng Git Bash, mỗi khối lệnh trong một terminal. PostgreSQL phải đang chạy.

```bash
cd "/f/DATN CODE/BE"
./.venv/Scripts/python.exe manage.py migrate
./.venv/Scripts/python.exe manage.py runserver 127.0.0.1:8000
```

```bash
cd "/f/DATN CODE/FE"
npm run dev -- --host localhost --port 5173 --strictPort
```

FE dùng `VITE_DATA_SOURCE=api`. Django gọi Google qua HTTPS. Hai tiến trình trên đủ cho AI. Cấu hình trong `BE/.env`, khởi động lại Django sau khi thay đổi.

| Biến | Ý nghĩa |
|---|---|
| AI_PROVIDER | gemini |
| GEMINI_API_KEY | Khóa của project Google AI Studio. Điền trên máy. |
| GEMINI_MODEL | Mặc định gemini-3.5-flash-lite. Model được chọn phải hỗ trợ generateContent và structured output. |
| AI_TIMEOUT_SECONDS | 40 giây mặc định, hỗ trợ từ 3 đến 60 giây. |
| AI_CALLS_PER_MINUTE | Mặc định 10 lần bắt đầu gọi AI trong một phút cho mỗi tài khoản, dùng chung giữa tạo nháp, preview và chat. |

Một tài khoản có tối đa một lượt AI đang xử lý. PostgreSQL lưu ID lượt gọi, loại thao tác, chủ sở hữu, hạn và kết quả. Django kết thúc transaction trước khi gọi Gemini và kiểm tra lượt xử lý, quyền, phiên bản khi ghi. Khi tiến trình bị dừng, lượt quá hạn nhường chỗ và kết quả đến trễ bị từ chối. Ứng dụng không tự động gọi lại Gemini khi lỗi. Người dùng có thể thử lại. Trạng thái HTTP 429 có thông báo riêng cho giới hạn nội bộ và hạn mức Google; 503 cho cấu hình, timeout hoặc dịch vụ tạm gián đoạn; 502 cho đầu ra lỗi; 409 cho xung đột; 422 khi không thể đáp ứng ràng buộc lịch.

## Kiểm tra trên giao diện

1. Đăng nhập bằng tài khoản thành viên. Vào `/lap-lich-trinh`, chọn thành phố có địa điểm công khai thuộc danh mục hoạt động. Nhập ngày đi, số ngày, số người, sở thích và ngân sách. Ngân sách tính cho hoạt động tham quan của **cả đoàn, cả chuyến**. Vé máy bay, khách sạn, ăn uống và di chuyển ngoài danh mục nằm ngoài phạm vi.
2. Ở danh sách gợi ý, chọn địa điểm rồi bấm **Tạo lịch trình bằng AI**. Django xếp hạng ứng viên theo khu vực, sở thích, nhịp độ và ngân sách. Tối đa 40 địa điểm cùng thông tin tham khảo, mỗi điểm tối đa 3 dịch vụ công khai, được gửi đến model. Ngày do BE xác định. Mỗi hoạt động tham quan cần ID hợp lệ. BE kiểm tra trùng hoạt động, thứ tự giờ, chi phí nhóm và phiên bản catalog; giá chưa biết giữ null. Không có địa điểm hợp lệ thì điều chỉnh khu vực hoặc thêm dữ liệu catalog.
3. Ở chi tiết, chọn một ngày rồi nhập yêu cầu, ví dụ “Chuyển giờ tham quan sang buổi chiều”. So sánh trước và sau. **Áp dụng** chỉ sửa ngày được chọn. **Lưu lịch trình** ghi bản chính thức. Yêu cầu bị lỗi vẫn giữ bản hợp lệ trước đó. Nháp hết hạn sau 24 giờ theo BE.
4. Mở **Chat AI** từ lịch trình hoặc mở `/chat` để hỏi chung. Hỏi “Ngày 1 có địa điểm nào?” rồi hỏi tiếp “Chi phí đó dành cho mấy người?”. Tải lại để xem lịch sử đúng tài khoản. Nếu lỗi, bấm **Thử lại** ở câu hỏi đã lưu. Chat hiển thị văn bản thuần đã escape. Câu trả lời hỗ trợ tham khảo; dữ liệu đặt chỗ và thanh toán thuộc module nghiệp vụ tương ứng.
5. Ngữ cảnh chat gồm câu hỏi hiện tại, tối đa 6 lượt đã trả lời trước đó, thông tin ngày của lịch đang được phép đọc và tối đa 12 địa điểm công khai. Hỏi về một ngày cụ thể sẽ giới hạn phần lịch gửi đi. Lịch đã xóa hoặc nháp hết hạn được tháo liên kết khi đọc; chủ sở hữu vẫn xem được lịch sử hội thoại. Chat không có công cụ thực thi lệnh hay thao tác đơn hàng.

## API và dữ liệu

Tiền tố `/api/v1`. Toàn bộ các route dưới đây yêu cầu phiên đăng nhập. POST dùng CSRF.

| Thao tác | API / đầu vào | Kết quả |
|---|---|---|
| Tạo nháp | POST /trip-requests/{id}/generate-draft · selectedDestinationIds | Itinerary, dùng lại nháp còn hiệu lực cho cùng yêu cầu và lựa chọn |
| Xem trước | POST /itineraries/{id}/days/{day}/regenerate-preview · prompt, expectedVersion | Đề xuất riêng theo ngày; gửi lại cùng prompt và phiên bản sử dụng bản xem trước đang lưu |
| Áp dụng | POST /itineraries/{id}/days/{day}/apply-preview · activities, expectedVersion | Đối chiếu với dữ liệu BE, tăng phiên bản và trả lịch trình |
| Danh sách chat | GET /chat/conversations | ChatConversation[] theo lần cập nhật, có tin nhắn theo thứ tự |
| Mở chat | POST /chat/conversations · itineraryId hoặc null | Hội thoại theo lịch trình được dùng lại; null tạo phiên chung mới |
| Gửi | POST /chat/conversations/{id}/messages · content, clientMessageId (UUID) | Tối đa 2000 ký tự. FE giữ khóa cho lần gửi chưa rõ kết quả. Gửi lại cùng khóa trả về lượt đã lưu, cùng khóa khác nội dung trả 409 |
| Thử lại | POST /chat/conversations/{id}/messages/{userMessageId}/retry | Thử lại câu lỗi gần nhất. Câu đã có đáp án trả lại nguyên hội thoại |

Server lưu từng cặp hỏi–đáp trong một ChatTurn, cung cấp ID riêng cho mỗi tin nhắn trên FE. Tin người dùng có trạng thái SENT, PENDING hoặc ERROR. Lỗi sau khi đã nhận câu hỏi trả mã phù hợp và meta.failedUserMessageId để FE nạp lại câu đã lưu. Giới hạn ngữ cảnh gửi tới Gemini độc lập với việc thành viên xem lại lịch sử. Hợp đồng hiện tại trả danh sách hội thoại dạng mảng.

## Bản đồ file

| Phần cần sửa | File |
|---|---|
| Model, schema yêu cầu, lời nhắc, timeout và lỗi Gemini | `triploom/settings.py`, `planning/providers.py`, `planning/gemini.py` |
| Xếp hạng, chọn dữ liệu công khai, ngữ cảnh nhiều lượt | `planning/recommendations.py`, `planning/context.py` |
| Kiểm tra đầu ra, tính lại chi phí, nháp và preview | `planning/generation.py`, sử dụng `planning/serializers.py` và `planning/itineraries.py` |
| Chống gọi chồng, lưu hội thoại, quyền, API | `planning/usage.py`, `planning/chat.py`, `planning/chat_views.py`, `planning/urls.py` |
| Bảng AIInvocation, Conversation, ChatTurn và khóa nhận biết preview | `planning/models.py`, `planning/migrations/0002_daypreview_prompt_hash_aiinvocation_conversation_and_more.py` |
| FE | `src/api/adapters/api-adapter.ts`, `data-source.ts`, `src/api/contracts/itinerary.ts`, `src/features/chat/`, `RecommendationsPage.ts`, `ItineraryDetailPage.ts` |
| Kiểm thử | `planning/tests.py`, `planning/test_ai.py`, `qa/browser.py`, `qa/gemini_live.py` |

## Chạy kiểm thử

Từ BE dùng `./.venv/Scripts/python.exe manage.py test planning qa.browser.AccountBrowserTest.test_planning_pages qa.browser.AccountBrowserTest.test_chat_failure_retry_history_and_text`. Các ca này chạy trên PostgreSQL test, dùng phản hồi nhà cung cấp kiểm soát được, gồm lỗi key, timeout, 429/503, JSON sai, phiên bản, tranh chấp, quyền và hiển thị văn bản trên Chrome.

Kiểm tra tích hợp thật riêng bằng `TRIPLOOM_TEST_GEMINI_LIVE=1 ./.venv/Scripts/python.exe manage.py test qa.gemini_live`. Lệnh gửi yêu cầu thực đến Google, dùng catalog và tài khoản thử trên database test. Bài thử tạo nháp, preview, áp dụng và hỏi hai lượt; được phép thử lại một lần khi Google báo dịch vụ tạm thời chưa sẵn sàng. Kiểm thử không thêm dữ liệu mẫu vào database phát triển.

[Gemini generateContent](https://ai.google.dev/api/generate-content) · [Structured output](https://ai.google.dev/gemini-api/docs/structured-output) · [Model và hạn mức theo gói](https://ai.google.dev/gemini-api/docs/pricing)

## Kết quả bàn giao

- Django system check, kiểm tra migration và migration planning.0002 trên PostgreSQL local đều đạt. Lượt kiểm tra tổng hợp đạt 92/92, gồm 2 luồng Chrome và 1 bài tích hợp Gemini thật. Sau khi bổ sung phiên bản catalog vào khóa dùng lại preview, chạy lại 17/17 bài planning đạt.
- Bài tích hợp thật dùng gemini-3.5-flash-lite, kiểm tra bốn phản hồi đã lưu thành công qua API Django (tạo nháp, preview, hai câu chat), áp dụng ngày mới và giữ thứ tự hội thoại. Dữ liệu dùng cho lần kiểm tra này được tạo trong database test riêng.
- FE đạt typecheck, 21/21 bài Vitest và build Vite ở thư mục tạm. Google từng trả 503 khi thử model gemini-3.1-flash-lite. Ứng dụng báo lỗi để người dùng thử lại.
- Khi bàn giao, database phát triển có 0 địa điểm công khai. Để tự test tạo nháp cần tạo/bật danh mục và địa điểm trong khu vực muốn đi. Chat chung dùng được khi catalog rỗng; câu hỏi về dữ liệu catalog sẽ thiếu cơ sở để đưa giá hoặc địa điểm cụ thể.
