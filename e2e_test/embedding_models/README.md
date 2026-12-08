# Test chất lượng embedding: tìm kiếm bằng chữ và gợi ý sự kiện liên quan

## 1. Ý tưởng

Dịch vụ AI dùng **vector của sự kiện** (embedding) cho 2 việc:
- **Tìm kiếm bằng chữ** (`/search`): so câu người dùng gõ với nội dung sự kiện, lai thêm tìm theo từ khóa, gộp bằng RRF.
- **Gợi ý sự kiện liên quan** (`/recommend/feed`, `/recommend/similar`): so sự kiện với sự kiện.

Bài test trả lời 3 câu hỏi bằng số liệu, thay vì cảm tính:
1. Vector có tìm tốt hơn tìm theo từ khóa không, và lai hai cách có tốt hơn không?
2. Model nào tốt nhất cho từng việc trên dữ liệu thật của dự án?
3. Gợi ý "liên quan" có đúng với sở thích của người dùng không?

Thiết kế và lý do chọn model nằm trong `docs/EMBEDDING_VA_TIM_KIEM.md`. Thư mục này chỉ chứa phần **đo**.

## 2. Phương pháp

Dữ liệu là **62 sự kiện seed** của backend, đọc thẳng từ DB `eventhub_db`. Hai script chỉ ĐỌC DB, vector và điểm của bài test ghi vào thư mục `run_data/` riêng.

### 2.1. Đo tìm kiếm: `evaluate_search.py` + `search_queries.json`

- **Bộ câu hỏi:** 42 câu tìm kiếm viết theo lời người dùng, **không chép tên sự kiện**. Có câu diễn đạt khác chữ ("chạy bộ ngắm biển"), câu tên riêng ("Đen Vâu"), câu gõ không dấu ("nhac trinh cong son"). Mỗi câu có danh sách sự kiện đúng (gán bằng tay).
- **So 4 cách xếp hạng:** chỉ từ khóa (full-text PostgreSQL), chỉ vector, lai RRF trọng số 1:1, lai RRF trọng số 3:1 (đang dùng).
- **Chỉ số (thường dùng để đánh giá hệ thống tìm kiếm):**
  - **Recall@5**: trong các sự kiện đúng, bao nhiêu % nằm trong 5 kết quả đầu.
  - **MRR@10**: 1 / thứ hạng của sự kiện đúng đầu tiên. 1.0 nghĩa là luôn đứng đầu.
  - **nDCG@10**: chấm cả danh sách 10 kết quả, sự kiện đúng càng đứng trên càng nhiều điểm.
  - Thời gian mã hóa 1 câu tìm kiếm.

### 2.2. Đo gợi ý liên quan trên toàn bộ sự kiện: cũng trong `evaluate_search.py`

- Với **mỗi** sự kiện, lấy 5 sự kiện có vector giống nhất, đếm bao nhiêu % **cùng thể loại** (Precision@5 theo thể loại).
- Thể loại **chỉ dùng làm đáp án để chấm**, không dùng để gợi ý. Đây là thước đo gián tiếp: nếu vector hiểu nội dung thì sự kiện giống nhau phần lớn sẽ cùng thể loại.
- Đo cả vector gốc lẫn vector đã trừ trung bình (mean-centering).

### 2.3. Đo gợi ý liên quan theo người dùng: `test_related_personas.py`

- **7 người dùng giả lập** với sở thích khác nhau (fan EDM, dân chạy bộ, dân công nghệ AI, tín đồ ẩm thực, yêu nghệ thuật, thích nhạc nhẹ, khởi nghiệp). Mỗi người xem, đặt hoặc mua vài sự kiện.
- Chạy **đúng luồng thật** của dự án: log hành vi → công thức điểm yêu thích (cả luật chống F5, nhớ sự kiện đã mua) → chọn sự kiện gốc → embedding → hàm `get_feed_page` của API `/recommend/feed` (chấm 6 sự kiện "giống" ở part 0).
- Đếm trong 6 gợi ý có bao nhiêu sự kiện đúng chủ đề người đó quan tâm.
- Tính cả **mức tối đa làm được**: số sự kiện đúng chủ đề còn mở bán (ví dụ ẩm thực chỉ còn 3 sự kiện mở bán thì tối đa là 3/6), để không chấm oan hàm gợi ý.

## 3. Cách chạy

Cần PostgreSQL đang chạy, DB `eventhub_db` đã có dữ liệu seed. Lần đầu sẽ tự tải model từ Hugging Face.

```
cd e2e_test/embedding_models
python evaluate_search.py
python test_related_personas.py
```

So model khác: đặt biến môi trường trước khi chạy, ví dụ `SEARCH_MODEL_NAME=intfloat/multilingual-e5-base` hoặc `RELATED_MODEL_NAME=...`. `evaluate_search.py` ghi bảng kết quả ra file `result_<model tìm kiếm>__<model liên quan>.md`, dán thẳng vào báo cáo được.

## 4. Kết quả (cấu hình đang dùng)

Model tìm kiếm `intfloat/multilingual-e5-small`, model gợi ý liên quan `paraphrase-multilingual-MiniLM-L12-v2`.

**Tìm kiếm (42 câu):**

| Cách tìm | Recall@5 | MRR@10 | nDCG@10 |
|---|---|---|---|
| Chỉ từ khóa (PostgreSQL full-text) | 0.879 | 0.893 | 0.889 |
| Chỉ vector (embedding) | **0.976** | **0.976** | **0.970** |
| Lai RRF trọng số 1:1 | 0.970 | 0.945 | 0.948 |
| **Lai RRF trọng số 3:1 (đang dùng)** | **0.976** | 0.964 | 0.963 |

Mã hóa 1 câu tìm kiếm mất khoảng 26 đến 31 ms.

**So sánh model:**

| Model | Tìm bằng vector: Recall@5 / MRR@10 | Liên quan: cùng thể loại (vector gốc / đã trừ trung bình) |
|---|---|---|
| **multilingual-e5-small** (dùng cho tìm kiếm) | **0.976 / 0.976** | 72.6% / 75.2% |
| multilingual-e5-base | 0.929 / 0.931 | 71.9% / 74.2% |
| **paraphrase-multilingual-MiniLM-L12-v2** (dùng cho gợi ý liên quan) | 0.940 / 0.862 | **81.0%** / 79.0% |
| BAAI/bge-m3 | không chạy được trên máy thử (thiếu RAM) | |

**7 người dùng giả lập (MiniLM):**

| Người dùng | Đúng chủ đề / 6 | Tối đa làm được |
|---|---|---|
| Fan EDM | 2 | 5 |
| Dân chạy bộ | 5 | 5 |
| Dân công nghệ AI | 5 | 6 |
| Tín đồ ẩm thực | 3 | 3 |
| Yêu nghệ thuật | 3 | 4 |
| Thích nhạc nhẹ | 6 | 6 |
| Khởi nghiệp | 2 | 4 |
| **Tổng** | **26** | **33 (78.8%)** |

## 5. Đọc kết quả

- **Vector tìm tốt hơn từ khóa rõ rệt**, nhất là câu diễn đạt khác chữ trong sự kiện.
- **Lai RRF chỉ nhỉnh kém vector đơn thuần một chút** (MRR 0.964 so với 0.976). Lý do: full-text PostgreSQL tách tiếng Việt theo âm tiết ("ứng dụng" thành "ứng", "dụng") nên hay khớp nhầm. Vì vậy từ khóa chỉ làm phụ (trọng số 1, vector 3). Từ khóa vẫn được giữ để bắt đúng tên riêng và tìm ra ngay sự kiện vừa tạo khi vector chưa kịp mã hóa.
- **Mỗi model mạnh một việc:** e5-small tìm kiếm tốt nhất, MiniLM gợi ý liên quan tốt nhất. Dự án dùng cả hai (process API khoảng 1.1 GB RAM).
- **Model lớn hơn chưa chắc tốt hơn:** e5-base kém e5-small trên dữ liệu sự kiện ngắn của dự án.
- **Gợi ý liên quan:** chủ đề riêng biệt (chạy bộ, ẩm thực, nhạc nhẹ, công nghệ) gần như đạt tối đa. Fan EDM và khởi nghiệp còn lẫn chủ đề khác (eSports, lễ hội ẩm thực, hội thảo cloud).

## 6. Hạn chế

- **Bộ đánh giá nhỏ** (42 câu, 62 sự kiện, 7 người dùng) và **do chính dự án soạn**. Khác biệt 0.01 tương đương 1 câu hỏi.
- Một số lựa chọn (tiền tố e5, cách ghép chữ, trọng số RRF 3:1) được chỉnh dựa trên chính bộ câu hỏi này, nên số liệu có thể lạc quan hơn thực tế. Cách kiểm tra chặt chẽ hơn: soạn thêm 20 đến 30 câu mới chưa từng dùng để chỉnh, rồi chạy lại.
- "Cùng thể loại" là thước đo gián tiếp, và vài sự kiện seed còn gắn sai thể loại (ví dụ sự kiện 75 "Tech & AI Summit" ghi là Thể thao).
- Bằng chứng mạnh nhất là đo trên người dùng thật: khi hệ thống chạy, tính tỷ lệ bấm (CTR) của từng phần gợi ý qua `session_id` đã có sẵn trong log.

## 7. Các file

| File | Việc làm |
|---|---|
| `evaluate_search.py` | Đo tìm kiếm (Recall@5, MRR@10, nDCG@10) và gợi ý liên quan (Precision@5 theo thể loại) |
| `search_queries.json` | 42 câu tìm kiếm và đáp án |
| `test_related_personas.py` | Đo gợi ý liên quan với 7 người dùng giả lập, chạy đúng luồng thật |
| `result_*.md` | Bảng kết quả của lần chạy gần nhất |
