# EVENTHUB AI RECOMMENDATION SERVICE (v1.0)

Dịch vụ Trí tuệ Nhân tạo Gợi ý Sự kiện Đa Sở thích (Multi-Interest Recommendation Engine) kết hợp Vector Embedding Ngữ nghĩa, Lực kéo Hành vi Thời gian thực, Ưu tiên Địa phương và Thuật toán Đa dạng hóa Đề xuất Phân trang (Diversity Re-ranking & Category Quota).

---

## 1. TỔNG QUAN KIẾN TRÚC HỆ THỐNG

Dự án được xây dựng dưới dạng một Microservice độc lập bằng **Python 3.12 / FastAPI**, sử dụng **ChromaDB** làm Cơ sở dữ liệu Vector và tích hợp bất đồng bộ với **Spring Boot Backend** thông qua mô hình **Transactional Outbox Pattern** trên **PostgreSQL**.

```mermaid
flowchart LR
    subgraph Client ["Client Layer"]
        FE["React Frontend<br/>(HomePage 5-column Grid)"]
    end

    subgraph Service ["AI Service Layer (FastAPI Port 8000)"]
        REC["Multi-Interest Engine<br/>(u_behavior, u_recent, u_profile)"]
        DIV["Diversity & Quota Allocator<br/>(Soft MMR: Max 2/cat/page)"]
        WORKER["Outbox Sync Worker<br/>(Cron 10s non-blocking)"]
        CHROMA[("ChromaDB Vector Store<br/>384-dimensional cosine")]
    end

    subgraph Storage ["Database Layer (PostgreSQL 5433)"]
        DB[("PostgreSQL Database<br/>events, interactions, outbox")]
    end

    FE -->|"GET /ai/recommend/{id}?top_k=10"| REC
    REC -->|"Fetch Candidates & Profile"| CHROMA
    REC -->|"Fetch Interaction Timeline"| DB
    REC --> DIV
    DIV -->|"Return Top 10 (Page 1 & 2)"| FE
    WORKER -->|"Scan Pending Outbox Logs"| DB
    WORKER -->|"Encode & Upsert Vectors"| CHROMA
```

---

## 2. CÁC TÍNH NĂNG & THUẬT TOÁN CỐT LÕI

### 2.1. Kiến trúc Đa Vector Sở Thích (Multi-Interest Max-Pooling)
Khắc phục hiện tượng "bằng hòa" và "mất trí nhớ thảm họa" bằng cách duy trì 3 không gian vector độc lập cho mỗi khách hàng:
1. **$\vec{u}_{\text{behavior}}$ (Hành vi lâu dài):** Tổng hợp từ lịch sử `VIEW` (kèm dwell time), `CLICK`, `SEARCH_CLICK`, và `BOOK`, suy biến theo thời gian tương tác qua hàm mũ $d(\Delta t) = \exp(-0.05 \cdot \Delta t)$.
2. **$\vec{u}_{\text{recent}}$ (Ý định phiên gần nhất):** Chiết xuất từ 1–3 hành vi mới nhất trong phiên, giúp phá vỡ thế "vector cứng" và phản ánh ngay lập tức chủ đề khách hàng vừa tìm hiểu.
3. **$\vec{u}_{\text{profile}}$ (Mỏ neo hồ sơ cá nhân):** Trích xuất từ giới tính, độ tuổi, thành phố sinh sống và thể loại yêu thích khai báo, giải quyết triệt để bài toán Khởi động nguội (Cold-Start).

$$\text{TasteScore}(e) = \max\left( \cos(\vec{u}_{\text{behavior}}, \vec{e}),\; \cos(\vec{u}_{\text{recent}}, \vec{e}),\; \cos(\vec{u}_{\text{profile}}, \vec{e}) \right)$$

### 2.2. Điểm thưởng Ý định Phiên (Session Recency Intent Bonus)
Khi người dùng vừa click xem một sự kiện (ví dụ: *Lãnh đạo, Khởi nghiệp*), các sự kiện có độ tương đồng ngữ nghĩa cao với ý định này ($\cos(\vec{u}_{\text{recent}}, \vec{e}) > 0.50$) được cộng ngay điểm thưởng:
$$\text{RecentBonus}(e) = 0.15 \times \cos(\vec{u}_{\text{recent}}, \vec{e})$$

### 2.3. Ưu tiên Vị trí Địa lý (City Location Boost)
Sự kiện diễn ra tại cùng thành phố sinh sống của người dùng được cộng thêm điểm ưu tiên theo chuẩn ACM RecSys:
$$\text{CityBonus}(e) = +0.20 \quad (\text{nếu cùng thành phố})$$

$$\text{RawScore}(e) = \text{TasteScore}(e) + \text{RecentBonus}(e) + \text{CityBonus}(e)$$

### 2.4. Thuật toán Đa dạng hóa Đề xuất & Phân trang (Diversity Re-ranking)
* **Giải quyết bài toán "Vector cứng":** Ngăn chặn tình trạng 1 thể loại duy nhất độc chiếm toàn bộ 10 vị trí gợi ý.
* **Hạn mức danh mục theo trang (Category Quota):**
  * Top 10 sự kiện được chia thành 2 trang: **Trang 1** (slots 1–5) và **Trang 2** (slots 6–10).
  * Mỗi thể loại xuất hiện tối đa **2 sự kiện trên mỗi trang** ($C_{\text{max}} = 2$).
  * **Trang 1:** Tập trung vào ý định vừa xem + sở thích cốt lõi + sự kiện địa phương.
  * **Trang 2:** Mở rộng sang các thể loại phong phú khác (Hòa nhạc, Thể thao, Hội thảo) đáp ứng đúng mong muốn: *"không gợi ý trang này thì trang khác"*.
* **Chuẩn hóa điểm số hiển thị:**
  $$\text{DisplayScore}(e) = \text{round}\left( \min\left(0.98, \max\left(0.55, \frac{\text{RawScore}(e)}{1.25}\right)\right), 4 \right)$$
  Hiển thị nhãn trên thẻ: `AI 75%` đến `AI 98%`.

---

## 3. CẤU TRÚC THƯ MỤC DỰ ÁN

```text
eventhub-ai/
├── README.md                                          # Tài liệu kỹ thuật tổng quan (file này)
├── .gitignore                                         # Quy tắc bỏ qua file rác, vector local, env
├── .env.example                                       # Mẫu biến môi trường cấu hình kết nối DB
├── docs/
│   └── BAO_CAO_KHOA_HOC_HE_THONG_GOI_Y_AI.md         # Báo cáo khoa học chuyên sâu chi tiết công thức
├── sql/
│   ├── V7__add_ai_recommendation_tracking.sql         # Migration tạo bảng hộp thư Outbox & đánh giá
│   ├── V8__add_user_ai_sync_logs_and_profile_fields.sql# Migration bổ sung cột city, preferences & sync log
│   └── sample_queries.sql                             # Các truy vấn kiểm tra dữ liệu và đánh giá
└── ai_service/
    ├── requirements.txt                               # Danh sách thư viện Python phụ thuộc
    ├── config.py                                      # Cấu hình kết nối, trọng số hành vi và hệ số suy biến
    ├── db.py                                          # Tầng kết nối PostgreSQL & truy vấn nghiệp vụ
    ├── engine.py                                      # Lõi AI: Embedding, Multi-Interest, Diversity Re-ranking
    ├── main.py                                        # Tầng API RESTful (FastAPI) & Background Auto-Sync
    └── test_embedding.py                              # Script kiểm tra nhanh mô hình nhúng
```

---

## 4. HƯỚNG DẪN CÀI ĐẶT & KHỞI CHẠY

### 4.1. Yêu cầu môi trường
* Python 3.10 trở lên (khuyên dùng Python 3.11 hoặc 3.12).
* PostgreSQL 15+ đang chạy (mặc định port `5433`, database `eventhub_db`).

### 4.2. Cài đặt các thư viện phụ thuộc
```bash
cd ai_service
pip install -r requirements.txt
```

### 4.3. Cấu hình biến môi trường
Tạo file `.env` từ `.env.example` hoặc chỉnh sửa trực tiếp trong `ai_service/config.py`:
```env
DB_HOST=localhost
DB_PORT=5433
DB_NAME=eventhub_db
DB_USER=postgres
DB_PASSWORD=123456
CHROMA_PATH=./chroma_data
EMBEDDING_MODEL_NAME=sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2
```

### 4.4. Khởi chạy Server
```bash
cd ai_service
python -m uvicorn main:app --host 0.0.0.0 --port 8000 --reload
```
Truy cập tài liệu Swagger UI tương tác trực tiếp tại: [http://localhost:8000/docs](http://localhost:8000/docs)

---

## 5. TÀI LIỆU API (API SPECIFICATION)

### 5.1. `GET /ai/recommend/{user_id}?top_k=10`
Trả về danh sách Top card sự kiện được cá nhân hóa và đa dạng hóa theo từng trang.
* **Tham số URL:** `user_id` (ID khách hàng, truyền `0` nếu là khách vãng lai).
* **Query Params:** `top_k` (Mặc định: 10, tối đa: 50).
* **Mẫu Response:**
```json
{
  "rec_log_id": 104,
  "user_id": 13,
  "strategy": "MULTI_INTEREST_DIVERSIFIED",
  "user_city": "Hà Nội",
  "history_interaction_count": 80,
  "recommended_event_ids": [23, 52, 25, 20, 57, 53, 59, 46, 17, 55],
  "cards": [
    {
      "id": 23,
      "name": "Lễ Hội Bia Thủ Công & BBQ Khói Lửa",
      "categoryName": "Ẩm thực & Lễ hội văn hóa",
      "similarityScore": 0.9161,
      "recLogId": 104
    }
  ]
}
```

### 5.2. `POST /ai/interactions`
Tiếp nhận luồng stream hành vi tương tác của người dùng (`VIEW`, `CLICK`, `SEARCH_CLICK`) kèm số giây dừng lại đọc (`dwell_seconds`).

### 5.3. `POST /ai/sync-events` & `POST /ai/sync-users`
Kích hoạt quét thủ công hộp thư outbox để nhúng vector sự kiện mới hoặc tính lại Profile Anchor Vector.

### 5.4. `POST /ai/rebuild-all`
Quét toàn bộ cơ sở dữ liệu PostgreSQL và tính toán lại toàn bộ Vector trong ChromaDB từ đầu.

---

## 6. BÁO CÁO KHOA HỌC CHI TIẾT
Để xem báo cáo khoa học đầy đủ kèm chứng minh toán học, công thức suy biến, đồ thị phân rã vector và số liệu thực nghiệm, vui lòng đọc tài liệu:
👉 **[BÁO CÁO KHOA HỌC HỆ THỐNG GỢI Ý AI](docs/BAO_CAO_KHOA_HOC_HE_THONG_GOI_Y_AI.md)**
