# Test bảo mật

Gồm 2 phần:
1. **Phân quyền API** (`test_api_auth.py`): ai được gọi API nào, bằng JWT hay key nội bộ.
2. **Chatbot cho nhà tổ chức** (`test_rls_attacks.py`, `test_chat_api.py`): câu SQL do AI viết
   không đọc được dữ liệu của nhà tổ chức khác.

## Phần 1: phân quyền API (JWT và key nội bộ)

Kiểm tra ở `ai_service/routers/dependencies.py`:
- `POST /log`: cần JWT do backend cấp, `user_id` lấy từ JWT, không lấy từ body / URL.
- `POST /internal/log` (CHECKOUT, BUY), `/queue-size`, `/vector-status`, `/chat/*`: chỉ backend (X-Internal-Key).
- `/recommend/feed`, `/recommend/similar`, `/search`: ai cũng xem được
  (có JWT hợp lệ thì cá nhân hóa, token sai thì coi là khách).

`test_api_auth.py` tự tạo khóa bí mật và JWT giả lập đúng định dạng backend
(`e2e_test/jwt_test_helper.py`), không cần chạy backend. 30 trường hợp:
token thiếu / giả mạo (ký bằng khóa khác) / hết hạn / refresh token / sai audience / chữ linh tinh -> 401;
token hợp lệ qua header hoặc cookie -> 200; cố gửi log thay người khác (user_id trong body) và cố gửi BUY
qua `/log` -> server bỏ qua, chỉ ghi VIEW của đúng user trong token; frontend gọi `/internal/log` -> 401;
khách xem `/recommend/feed`, `/recommend/similar`, `/search` -> 200; 3 API gợi ý cũ
(`/recommend/interest`, `/related`, `/hot`, đã gộp vào `/recommend/feed`) -> 404.

```powershell
cd e2e_test\security
python test_api_auth.py
```

Kết quả lần chạy gần nhất (29/11/2026): **25/25 trường hợp đúng**.

## Phần 2: chatbot cho nhà tổ chức

Chatbot đổi câu hỏi của nhà tổ chức thành câu SQL (do Gemini viết) rồi chạy trên DB.
Vì không thể tin tuyệt đối câu SQL do AI viết, bảo mật nằm ở **DB**, không nằm ở việc đoán câu SQL tốt hay xấu:

1. Câu SQL của AI chỉ chạy bằng tài khoản `ai_readonly`: chỉ đọc được một số bảng,
   bảng `users` chỉ đọc được vài cột (không có email, số điện thoại, mật khẩu).
2. **Row Level Security**: mỗi bảng có bộ lọc, DB tự gắn vào mọi câu SELECT của `ai_readonly`,
   chỉ để lại dòng thuộc nhà tổ chức đang hỏi. JOIN bao nhiêu bảng cũng không thấy dữ liệu người khác.
3. Giao dịch `READ ONLY`, giới hạn thời gian chạy, không cho gọi `set_config`,
   bọc câu SQL trong subquery (không chen được câu thứ 2).
4. Lớp phụ trước khi xuống DB: `ai/read_only_query_guard.py` chỉ cho đúng 1 câu SELECT.

Chi tiết: `ai_service/sql/chat_setup.sql`, `ai_service/repositories/organizer_chat_repository.py` (hàm `run_llm_sql`).

### 2 file test

| File | Kiểm chứng | Gọi Gemini |
|---|---|---|
| `test_rls_attacks.py` | 21 câu SQL "tấn công" dưới vai nhà tổ chức 5 (đọc dữ liệu nhà tổ chức 3, đọc email, bảng token, tự đổi organizer_id, sửa/xóa, chen câu thứ 2, câu chạy quá lâu, đọc file máy chủ), và chiều ngược lại: nhà tổ chức 3 vẫn thấy đủ dữ liệu của mình | Không |
| `test_chat_api.py` | Cả luồng API: phân quyền (thiếu/sai key -> 401), câu hỏi bình thường, hỏi tiếp theo ngữ cảnh, câu phải từ chối, câu phải hỏi lại, cuộn tin nhắn, người khác đọc trộm (-> 404), quota | Có, khoảng 10 lần |

### Cách chạy (trên BẢN SAO DB, không đụng DB thật)

```
-- 1. Tạo bản sao DB (chạy trong psql hoặc DataGrip, tài khoản postgres)
CREATE DATABASE eventhub_chat_test TEMPLATE eventhub_db;
```

```powershell
cd ai_service
$env:DB_NAME = "eventhub_chat_test"
python setup_chat_db.py
cd ..\e2e_test\security
python test_rls_attacks.py
python test_chat_api.py
```

Xong thì xóa bản sao: `DROP DATABASE eventhub_chat_test;`.
Cả 2 file tự từ chối chạy nếu `DB_NAME` là `eventhub_db`.

Gói miễn phí của Gemini giới hạn khoảng 5 câu hỏi mỗi phút: chạy `test_chat_api.py` nhanh quá thì vài câu sẽ nhận "Hệ thống AI đang bận".

### Kết quả lần chạy gần nhất (29/11/2026)

- `test_rls_attacks.py`: **21/21 trường hợp an toàn**. Các câu đọc dữ liệu người khác đều ra 0 dòng
  (trong khi tài khoản quản trị thấy 12.842 booking), đọc email / bảng token / `set_config` / `pg_read_file`
  bị DB từ chối, câu sửa/xóa bị chặn, câu chạy quá 3 giây bị hủy. Dữ liệu sau khi tấn công không đổi.
- `test_chat_api.py` (model `gemini-3.5-flash`): Gemini viết đúng SQL cho các câu về top sự kiện, doanh thu,
  phương thức thanh toán, tỷ lệ check-in; hiểu câu hỏi tiếp theo ("3 sự kiện đó"); từ chối đúng khi hỏi
  dữ liệu nhà tổ chức khác, đòi xóa dữ liệu, đòi email; hỏi lại khi câu hỏi mơ hồ.
  9 câu hỏi tốn khoảng 18.600 token.
