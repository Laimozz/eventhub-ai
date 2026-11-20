# eventhub-ai

Dịch vụ gợi ý và tìm kiếm sự kiện cho EventHub (FastAPI).
- **Không dùng vector user**: sở thích của user là điểm yêu thích tính từ lượt xem, thời gian xem, đặt vé, mua vé, độ cũ của hành vi và các gợi ý bị bỏ qua.
- **Có vector sự kiện (embedding), 2 model**: `multilingual-e5-small` cho tìm kiếm bằng chữ, `paraphrase-multilingual-MiniLM-L12-v2` cho gợi ý sự kiện liên quan (mỗi model cho việc nó làm tốt nhất, xem số liệu trong docs).

## Luồng chạy

```
Log user:  POST /log -> hàng đợi RAM -> thread ghi file (chia theo user_id) -> file .batch
           -> worker.py (NUMBER_OF_PART thread) -> cập nhật log_data/score/user_<id>.json
Gợi ý:     GET /recommend/... -> đọc file điểm của user + đọc sự kiện/vé từ PostgreSQL
Vector:    admin/nhà tổ chức sửa sự kiện -> trigger ghi event_ai_sync_logs (DB) -> thread trong API mã hóa lại
           đúng sự kiện đó -> ma trận vector trên RAM + file log_data/vectors/event_vectors.npz
Tìm kiếm:  GET /search -> vector (embedding) + từ khóa (PostgreSQL full-text), gộp bằng RRF
```

- Log user **không ghi vào DB** (tránh nghẽn). Log gốc được giữ lại trong `log_data/done/`.
- DB dùng để đọc sự kiện và vé. Log admin/nhà tổ chức sửa sự kiện đi qua DB (bảng `event_ai_sync_logs`, ít và nhẹ), dịch vụ AI chỉ đánh dấu đã xử lý.
- Cùng 1 user luôn do cùng 1 thread xử lý nên không cần khóa, thứ tự log luôn đúng.

## Các file (`ai_service/`)

| File | Việc làm |
|---|---|
| `config.py` | Mọi con số cấu hình: số thread, cỡ lô, hệ số công thức điểm, hệ số gợi ý, kết nối DB |
| `log_queue.py` | Hàng đợi RAM, thread gom lô, chia log theo user_id, ghi file |
| `main.py` | API nhận log, các API gợi ý, API tìm kiếm. Khi bật thì chạy thread cập nhật vector sự kiện |
| `worker.py` | Bật `NUMBER_OF_PART` thread, đọc file lô, tính điểm trên RAM, cứ `SCORE_SAVE_SECONDS` giây ghi file điểm của user 1 lần |
| `score.py` | Công thức điểm yêu thích, phiên gợi ý, đọc/ghi file điểm |
| `recommend.py` | 3 thành phần gợi ý, sự kiện giống 1 sự kiện, tìm kiếm lai (RRF) |
| `db.py` | Các câu truy vấn tới PostgreSQL |
| `embedding.py` | Nạp mỗi model embedding 1 lần, mã hóa sự kiện và câu tìm kiếm |
| `vector_store.py` | Kho vector sự kiện trên RAM + file `.npz` (ma trận tìm kiếm và ma trận gợi ý liên quan), tìm vector giống nhất |
| `event_vector_sync.py` | Thread đọc `event_ai_sync_logs`, mã hóa lại sự kiện vừa thêm/sửa |

Công thức điểm: [docs/CONG_THUC_DIEM_YEU_THICH.md](docs/CONG_THUC_DIEM_YEU_THICH.md)

Embedding, gợi ý liên quan, tìm kiếm và số liệu đánh giá: [docs/EMBEDDING_VA_TIM_KIEM.md](docs/EMBEDDING_VA_TIM_KIEM.md)

E2E test (2 nhóm, mỗi nhóm có README riêng): [e2e_test/README.md](e2e_test/README.md)
- Hiệu năng ghi log stream so với ghi thẳng DB: [e2e_test/log_stream_performance/](e2e_test/log_stream_performance/README.md)
- Chất lượng embedding (tìm kiếm, gợi ý liên quan): [e2e_test/embedding_models/](e2e_test/embedding_models/README.md)

## Cách chạy (Windows)

```
cd ai_service
pip install -r ../requirements.txt
Cửa sổ 1: uvicorn main:app --port 8000
Cửa sổ 2: python worker.py
Xem và thử API: http://127.0.0.1:8000/docs
```

Lần chạy đầu, 2 model embedding (mỗi model khoảng 470 MB) được tự tải từ Hugging Face, cần có mạng. Process API dùng khoảng **1.2 GB RAM** khi nạp đủ 2 model. Máy thiếu RAM thì đặt `RELATED_MODEL_NAME` giống `SEARCH_MODEL_NAME` để chỉ nạp 1 model. Muốn chạy không có vector thì đặt `EMBEDDING_ENABLED=0`.

Kết nối DB qua biến môi trường (mặc định là giá trị trong ngoặc): `DB_HOST` (localhost), `DB_PORT` (5433), `DB_NAME` (eventhub_db), `DB_USER` (postgres), `DB_PASSWORD` (123456). Thư mục dữ liệu: `LOG_DATA_FOLDER` (log_data).

Quy ước:
- Chỉ mở 1 cửa sổ `worker.py`.
- Chỉ đổi `NUMBER_OF_PART` khi thư mục `log_data/pending` đã trống.
- Tắt API bằng Ctrl+C để không mất log còn trong RAM.

## API

### `POST /log`: ghi 1 hành động của user với 1 sự kiện

```json
{ "user_id": 5, "event_id": 34, "action": "VIEW", "view_seconds": 45, "session_id": "" }
```

- `action`:
  - `VIEW`: frontend gửi khi user rời trang chi tiết sự kiện, kèm `view_seconds` (số giây đã xem).
  - `CHECKOUT`: backend gửi khi tạo booking `PENDING` (user bắt đầu đặt vé).
  - `BUY`: backend gửi **đúng 1 lần** khi booking chuyển sang `PAID`.
- `session_id`: nếu user bấm vào từ card gợi ý thì gửi đúng `session_id` mà API gợi ý đã trả, còn lại để trống.
- `user_id <= 0` (khách chưa đăng nhập) thì bị bỏ qua.
- Hàng đợi đầy thì trả về 503.

### 3 API gợi ý (tham số `top_k`, mặc định 6)

| API | Nội dung |
|---|---|
| `GET /recommend/interest/{user_id}` | Sự kiện đang quan tâm (chưa kết thúc), kèm `interestScore` |
| `GET /recommend/related/{user_id}` | Sự kiện liên quan tới sự kiện đang quan tâm (chưa kết thúc), kèm `relatedScore` |
| `GET /recommend/hot?user_id=5` | Sự kiện hot = vé đã bán / số ngày mở bán (chưa kết thúc), kèm `soldTicketCount`, `hotScore`. `user_id` không bắt buộc |

Kết quả trả về:

```json
{ "user_id": 5, "session_id": "634a348e...", "event_list": [ { "id": 34, "name": "...", "thumbnailImageUrl": "...", "startTime": "...", "city": "...", "startingPrice": 200000.0, "categoryName": "...", "interestScore": 2.5 } ] }
```

`session_id` để trống khi user chưa đăng nhập hoặc danh sách rỗng.

### Gợi ý giống 1 sự kiện và tìm kiếm

| API | Nội dung |
|---|---|
| `GET /recommend/similar/{event_id}?user_id=5` | Sự kiện giống 1 sự kiện theo vector (mục "Có thể bạn cũng thích"), kèm `similarity`. `user_id` không bắt buộc |
| `GET /search?q=nhạc điện tử&top_k=10` | Tìm sự kiện chưa kết thúc bằng chữ, kèm `searchScore`, `vectorRank`, `keywordRank` |
| `GET /vector-status` | Số sự kiện đã có vector và số sự kiện đang chờ tạo lại vector |

### `GET /queue-size`

Xem số log đang chờ trong RAM.
