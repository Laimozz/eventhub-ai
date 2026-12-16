# eventhub-ai

Dịch vụ gợi ý và tìm kiếm sự kiện cho EventHub (FastAPI).
- **Không dùng vector user**: sở thích của user là điểm yêu thích tính từ lượt xem, thời gian xem, đặt vé, mua vé, độ cũ của hành vi và các gợi ý bị bỏ qua.
- **Có vector sự kiện (embedding)** bằng `gemini-embedding-2`: mỗi sự kiện 2 vector, 1 để so với câu tìm kiếm, 1 để so sự kiện với sự kiện (gợi ý). Đo chất lượng: `e2e_test/embedding_models/evaluate_open_events.py`. Seed sự kiện demo: `python seed_data/seed_events.py`.

## Luồng chạy

```
Log user:  POST /log -> hàng đợi RAM -> thread ghi file (chia theo user_id) -> file .batch
           -> workers/interaction_score_worker.py (NUMBER_OF_PART thread) -> cập nhật bảng user_event_scores (PostgreSQL)
Gợi ý:     GET /recommend/... -> đọc điểm của user + sự kiện/vé từ PostgreSQL
Vector:    tạo/sửa/duyệt/hủy sự kiện -> backend ghi event_ai_sync_logs (DB) -> thread trong API mã hóa lại
           đúng sự kiện đó -> ma trận vector trên RAM + file log_data/vectors/event_vectors.npz
Tìm kiếm:  GET /search -> vector (embedding) + từ khóa (PostgreSQL full-text), gộp bằng RRF
Chat:      nhà tổ chức -> backend (JWT, role ORGANIZER) -> POST /chat -> Gemini viết SQL -> kiểm tra -> chạy bằng
           tài khoản ai_readonly (Row Level Security tự lọc theo nhà tổ chức) -> trả bảng kết quả
```

- Log user **không ghi vào DB** (tránh nghẽn). Log gốc được giữ lại trong `log_data/done/`.
- DB dùng để đọc sự kiện và vé. Log admin/nhà tổ chức sửa sự kiện đi qua DB (bảng `event_ai_sync_logs`, ít và nhẹ), dịch vụ AI chỉ đánh dấu đã xử lý.
- Cùng 1 user luôn do cùng 1 thread xử lý nên không cần khóa, thứ tự log luôn đúng.

## Cấu trúc thư mục (`ai_service/`)

Chia theo 3 tầng, mỗi tầng chỉ gọi tầng ngay dưới nó: **routers (controller) → services (nghiệp vụ) → repositories (SQL)**.
`models/` chỉ gồm lớp ứng với bảng DB, `dto/` là dữ liệu đi ra / vào (API, Gemini, log). Mỗi UC là 1 hàm lớn trong services (`get_feed_page`, `search_events`, `answer_question`), đọc từ trên xuống là thấy từng bước; kho vector và câu SQL sự kiện hot trả về `{id sự kiện: điểm}`, cuối cùng đóng gói DTO trả về. Mỗi dòng code tối đa 100 ký tự: cả dự án format cùng 1 kiểu theo `pyproject.toml` (chạy `python -m black .` ở thư mục gốc, cài bằng `pip install black`).

```
ai_service/
├── main.py                     tạo app, gắn các router, bật thread nền
├── config.py                   cấu hình dùng chung, đọc file .env (hằng số chỉ 1 file dùng thì khai báo ngay đầu file đó)
├── setup_chat_db.py            chuẩn bị DB cho chatbot (chạy 1 lần)
├── routers/                    CONTROLLER: nhận request, kiểm tra đầu vào, gọi services
│   ├── recommendation_router.py         /log, /recommend/*, /search, /vector-status
│   └── organizer_chat_router.py              /chat/* (chỉ backend gọi được, kiểm tra bằng Depends)
├── models/                     MODELS: mỗi lớp = 1 bảng DB mà AI service đọc / ghi
│   ├── user_score_model.py              UserEventScore (user_event_scores), UserScoreState (user_score_states)
│   └── ai_chat_model.py               AiConversation (ai_conversations), AiMessage (ai_messages)
├── dto/                        DTO: dữ liệu đi ra / vào AI service
│   ├── recommendation_dto.py            EventItem, FeedResponse, SearchResponse, RecommendResponse, ViewLogInput...
│   ├── organizer_chat_dto.py                 ChatInput, ChatResponse, MessageItem, ChatQuota, SqlAnswer (Gemini trả về)
│   ├── interaction_log_dto.py                  ActionLog, ShowLog (log gửi từ API sang worker)
│   └── assistant_dto.py            AssistantChatInput
├── services/                   NGHIỆP VỤ: ghép các bước
│   ├── recommendation_service.py        gợi ý cho bạn, sự kiện giống 1 sự kiện, tìm kiếm bằng vector Gemini
│   ├── interaction_score_service.py            công thức điểm yêu thích, phiên gợi ý
│   ├── vector_sync_service.py      đọc hộp thư event_ai_sync_logs, tạo lại vector sự kiện vừa sửa
│   └── organizer_chat_service.py             luồng 1 câu hỏi chat: quota -> LLM -> kiểm tra SQL -> chạy SQL -> lưu tin nhắn
├── repositories/               TẦNG SQL: chỉ chứa câu truy vấn
│   ├── base_db.py                  run_query, run_update, run_insert (tài khoản backend)
│   ├── recommendation_event_repository.py         sự kiện, vé, hộp thư vector
│   ├── interaction_score_repository.py         bảng điểm yêu thích user_event_scores, user_score_states
│   └── organizer_chat_repository.py          chạy SQL của AI (tài khoản ai_readonly), cuộc trò chuyện, tin nhắn, quota, log
├── ai/                         PHẦN AI
│   ├── gemini_embedding.py         đổi chữ thành vector bằng Gemini embedding
│   ├── event_vector_store.py             kho vector sự kiện trên RAM + file .npz
│   ├── gemini_client.py               gọi Gemini, ép trả về JSON (sql / clarify / refuse)
│   ├── read_only_query_guard.py                chỉ cho 1 câu SELECT
│   └── chat_prompt.md              prompt: mô tả bảng, luật, ví dụ
├── workers/                    CHẠY NỀN
│   ├── interaction_log_queue.py                hàng đợi RAM, gom lô, ghi file
│   └── interaction_score_worker.py                   NUMBER_OF_PART thread tính điểm từ file lô, ghi điểm vào DB
└── sql/
    └── chat_setup.sql              tài khoản chỉ đọc, Row Level Security, 4 bảng của chatbot
```

Công thức điểm: [docs/CONG_THUC_DIEM_YEU_THICH.md](docs/CONG_THUC_DIEM_YEU_THICH.md)

Embedding, gợi ý liên quan, tìm kiếm và số liệu đánh giá: [docs/EMBEDDING_VA_TIM_KIEM.md](docs/EMBEDDING_VA_TIM_KIEM.md)

E2E test (3 nhóm, mỗi nhóm có README riêng): [e2e_test/README.md](e2e_test/README.md)
- Hiệu năng ghi log stream so với ghi thẳng DB: [e2e_test/log_stream_performance/](e2e_test/log_stream_performance/README.md)
- Chất lượng embedding (tìm kiếm, gợi ý liên quan): [e2e_test/embedding_models/](e2e_test/embedding_models/README.md)
- Bảo mật (phân quyền API, JWT, chatbot với Row Level Security): [e2e_test/security/](e2e_test/security/README.md)

## Cách chạy (Windows)

```
cd ai_service
pip install -r ../requirements.txt
Cửa sổ 1: uvicorn main:app --port 8000
Cửa sổ 2: python -m workers.interaction_score_worker
Xem và thử API: http://127.0.0.1:8000/docs
```

Vector sự kiện tạo bằng Gemini embedding (`gemini-embedding-2`, dùng chung `GEMINI_API_KEY` với chatbot), lưu vào `log_data/vectors/event_vectors.npz`; lần chạy đầu tạo cho tất cả sự kiện (vài giây), sau đó chỉ tạo lại cho sự kiện vừa thêm/sửa. Gói miễn phí giới hạn 100 đoạn chữ/phút, hết lượt thì tự chờ rồi gửi lại. Muốn chạy không có vector thì đặt `EMBEDDING_ENABLED=0`.

Kết nối DB qua biến môi trường (mặc định là giá trị trong ngoặc): `DB_HOST` (localhost), `DB_PORT` (5433), `DB_NAME` (eventhub_db), `DB_USER` (postgres), `DB_PASSWORD` (123456). Thư mục dữ liệu: `LOG_DATA_FOLDER` (log_data).

Quy ước:
- Chỉ mở 1 cửa sổ worker.
- Chỉ đổi `NUMBER_OF_PART` khi thư mục `log_data/pending` đã trống.
- Tắt API bằng Ctrl+C để không mất log còn trong RAM.

**Xem log ở cửa sổ worker:** mỗi file lô mới, worker in từng log của từng user: lúc nào, làm gì (SHOW / VIEW / CHECKOUT / BUY),
điểm sự kiện trước -> sau, chống F5 có cắt điểm không, phiên gợi ý nào bị đóng và card nào bị trừ bao nhiêu
(`workers/interaction_log_printer.py`). Log tới cửa sổ worker chậm khoảng 2-3 giây (thời gian gom lô). 1 file lô in tối đa
`LOG_PRINT_MAX_PER_BATCH` log. Khi đo tải thì tắt bằng `LOG_PRINT_ENABLED=0`.

## API

### Phân quyền (kiểm tra ở `routers/dependencies.py`)

| Ai gọi | Cách xác thực | API |
|---|---|---|
| Người dùng đã đăng nhập (frontend) | JWT do backend cấp: cookie `access_token` (trình duyệt tự gửi) hoặc header `Authorization: Bearer <token>`. AI service kiểm tra chữ ký HS256, hạn dùng, issuer, audience bằng `JWT_SECRET` chung với backend. **`user_id` luôn lấy từ JWT**, không bao giờ lấy từ body hay URL | `POST /log` |
| Ai cũng được (có JWT thì cá nhân hóa) | Không bắt buộc | `GET /recommend/feed`, `GET /recommend/similar/{event_id}`, `GET /search` |
| Chỉ backend Spring | Header `X-Internal-Key` (giống `INTERNAL_API_KEY` trong `.env`) | `POST /internal/log`, `GET /queue-size`, `GET /vector-status` |
| Nhà tổ chức | JWT có `role = ORGANIZER` (frontend gọi thẳng), hoặc backend gọi thay với `X-Internal-Key` + `X-Organizer-Id` | `/chat/*` |

AI service chỉ kiểm tra chữ ký JWT, không tra phiên đăng nhập trong DB (để `POST /log` nhanh):
người vừa đăng xuất vẫn gửi được log tới khi token hết hạn (`JWT_ACCESS_TOKEN_TTL`, mặc định 15 phút).

**Lưu ý cho frontend:** backend đặt cookie `access_token` với path `/api`, nên trình duyệt chỉ gửi cookie
khi gọi đường dẫn bắt đầu bằng `/api`. Vì vậy phải proxy AI service vào `/api/ai-service/...` và bỏ tiền tố khi chuyển tiếp
(không dùng `/api/ai/...` vì trùng với chatbot `/api/ai/chat` của backend).
Ví dụ `vite.config.ts`:

```ts
'/api/ai-service': {
  target: 'http://localhost:8000',
  changeOrigin: true,
  rewrite: (path) => path.replace(/^\/api\/ai-service/, ''),
},
```

(đặt trước dòng `'/api'`; khi deploy làm tương tự trên nginx). Frontend gọi `/api/ai-service/recommend/feed`,
không cần tự gắn token.

### `POST /log`: user xem trang chi tiết sự kiện (frontend gửi, cần JWT)

```json
{ "event_id": 34, "view_seconds": 45, "session_id": "" }
```

- Frontend gửi khi user rời trang chi tiết sự kiện, kèm `view_seconds` (số giây đã xem).
- Không có `user_id`, không có `action`: luôn là `VIEW` của user trong JWT.
- `session_id`: nếu user bấm vào từ card gợi ý thì gửi đúng `session_id` mà API gợi ý đã trả, còn lại để trống.
- Chưa đăng nhập hoặc token sai: 401. Hàng đợi đầy: 503.

### `POST /internal/log`: đặt vé / mua vé (chỉ backend gửi, cần `X-Internal-Key`)

```json
{ "user_id": 5, "event_id": 34, "action": "BUY", "session_id": "" }
```

- `CHECKOUT`: backend gửi khi tạo booking `PENDING` (user bắt đầu đặt vé).
- `BUY`: backend gửi **đúng 1 lần** khi booking chuyển sang `PAID`.
- Frontend không gọi được API này, nên không ai tự gửi "đã mua vé" để gian lận điểm.

### `GET /recommend/feed`: mục "Gợi ý cho bạn" ở trang chủ

Tham số `part_of_sections` (0 = lần hiện đầu, mỗi lần bấm "Xem thêm" tăng 1) và `session_id` (lần đầu để trống,
các lần sau gửi lại mã vừa nhận). Mỗi part 12 sự kiện: part 0 = 6 sự kiện user thích nhất + 6 sự kiện giống,
các part sau giống ít dần, không lặp lại. Khách chưa đăng nhập nhận sự kiện hot / sắp diễn ra. Cách tính: `docs/CONG_THUC_DIEM_YEU_THICH.md` mục 2.

```json
{ "user_id": 5, "session_id": "634a348e...", "part": 0, "has_more": true, "event_list": [ { "id": 34, "name": "...", "startTime": "...", "startingPrice": 200000.0, "feedSource": "favorite", "interestScore": 2.5 } ] }
```

`feedSource` cho biết sự kiện lấy từ đâu: `favorite` (kèm `interestScore`), `similar` (kèm `relatedScore`),
`hot` (kèm `hotScore`), `upcoming`. User bấm vào card thì frontend gửi lại `session_id` trong `POST /log`.

### Gợi ý giống 1 sự kiện và tìm kiếm

| API | Nội dung |
|---|---|
| `GET /recommend/similar/{event_id}` | Sự kiện giống 1 sự kiện theo vector (mục "Có thể bạn cũng thích"), kèm `similarity` |
| `GET /search?q=nhạc điện tử&top_k=10` | Tìm sự kiện chưa kết thúc bằng chữ, kèm `searchScore`, `vectorRank`, `keywordRank` |

### Xem tình trạng hệ thống (chỉ backend)

| API | Nội dung |
|---|---|
| `GET /queue-size` | Số log đang chờ trong RAM |
| `GET /vector-status` | Số sự kiện đã có vector và số sự kiện đang chờ tạo lại vector |

### Chatbot AI cho nhà tổ chức (`/chat/*`)

Chỉ nhà tổ chức gọi được, theo 1 trong 2 cách (`get_current_organizer` trong `routers/dependencies.py`):
- **Frontend gọi thẳng** qua proxy `/api/ai-service/chat/...`: JWT (cookie `access_token`) phải hợp lệ và có `role = ORGANIZER`. Role khác bị 403. Id nhà tổ chức lấy từ JWT.
- **Backend gọi thay**: header `X-Internal-Key` (giống `INTERNAL_API_KEY` trong `.env`) và `X-Organizer-Id`.

| API | Việc làm |
|---|---|
| `POST /chat` | Gửi câu hỏi `{"conversation_id": 0, "question": "..."}`. Trả về `type` (sql / clarify / refuse / quota_exceeded), `message`, `sql`, `rows` |
| `GET /chat/conversations` | Danh sách cuộc trò chuyện |
| `GET /chat/{id}/messages?before_id=0` | Tin nhắn, cuộn lên thì truyền `before_id` = id tin cũ nhất đang hiện |
| `GET /chat/quota` | Số token còn lại trong tháng |

Chuẩn bị (1 lần):
1. Copy `ai_service/.env.example` thành `ai_service/.env`, điền `GEMINI_API_KEY`, `AI_READONLY_DB_PASSWORD`, `INTERNAL_API_KEY`, `JWT_SECRET`.
2. `cd ai_service` rồi `python setup_chat_db.py`: tạo tài khoản `ai_readonly`, bật Row Level Security, tạo 4 bảng `ai_plans`, `organizer_ai_subscriptions`, `ai_usage`, `ai_query_logs`.

Bảo mật: câu SQL do AI viết chỉ chạy bằng tài khoản `ai_readonly` (chỉ đọc, chỉ thấy dữ liệu của nhà tổ chức đang hỏi nhờ Row Level Security, không đọc được email/số điện thoại/token). Kiểm tra bằng 21 câu tấn công: `e2e_test/security/test_rls_attacks.py`.
