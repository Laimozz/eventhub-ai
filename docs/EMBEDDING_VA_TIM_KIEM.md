# Embedding sự kiện, gợi ý liên quan và tìm kiếm bằng chữ

Phần này dùng **vector của sự kiện** (embedding), **không dùng vector user**. Sở thích của user vẫn là điểm yêu thích tính từ log (xem `CONG_THUC_DIEM_YEU_THICH.md`).

## 1. Model embedding: 2 model, mỗi model cho 1 việc

Dự án dùng **2 model cùng lúc**, chọn theo số đo trên bộ đánh giá (mục 6):

| Việc | Model | Lý do |
|---|---|---|
| **Tìm kiếm bằng chữ** (so câu tìm kiếm với sự kiện) | `intfloat/multilingual-e5-small` (384 chiều) | Tìm kiếm tốt nhất: MRR@10 0.976. Được huấn luyện cho bài toán tìm kiếm (câu hỏi với tài liệu) |
| **Gợi ý liên quan** (so sự kiện với sự kiện) | `sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2` (384 chiều) | Gợi ý liên quan tốt nhất: 81.0% cùng thể loại. Được huấn luyện để so độ giống giữa 2 câu |

Cấu hình trong `config.py` (hoặc biến môi trường): `SEARCH_MODEL_NAME`, `RELATED_MODEL_NAME`. Đổi model thì vector tự được tạo lại hết. Đặt 2 tên giống nhau thì chỉ nạp 1 model, tiết kiệm RAM nhưng gợi ý liên quan kém hơn.

**RAM:** process API nạp đủ 2 model dùng khoảng **1.1 GB** (đo thực tế).

**Các model đã thử nhưng không chọn** (số liệu ở mục 6):
- `intfloat/multilingual-e5-base` (768 chiều): **kém hơn e5-small** trên dữ liệu của dự án (MRR 0.931 so với 0.976) và chậm gấp đôi. Một phần có thể vì cách ghép chữ và tiền tố đã được chỉnh trên e5-small.
- `BAAI/bge-m3` (1024 chiều, model đa ngôn ngữ mạnh nhất hiện nay): **không chạy được trên máy thử** (RAM 16 GB, chỉ còn khoảng 3 GB trống). Nạp model bị `MemoryError`. Server có RAM trống 4 GB trở lên thì có thể thử bằng cách đặt `SEARCH_MODEL_NAME=BAAI/bge-m3`, rồi chạy `e2e_test/embedding_models/evaluate_search.py` để so.
- Khi máy chỉ còn khoảng 1.5 GB trống, e5-base cũng không nạp được: Windows báo "paging file is too small" (lỗi 1455) và chương trình tắt đột ngột.

**Tiền tố của e5:** model họ e5 cần chữ `query: ` hoặc `passage: ` phía trước. Theo hướng dẫn của e5, khi so hai thứ cùng loại thì dùng `query: ` cho cả hai. Đo trên bộ đánh giá của dự án, dùng `query: ` cho cả sự kiện lẫn câu tìm kiếm tốt hơn (Recall@5 0.933 lên 0.976). MiniLM và bge-m3 không cần tiền tố.

## 2. Chữ nào của sự kiện được đem đi mã hóa

```
<tên sự kiện>. Thể loại: <tên thể loại>. Khách mời: <tên (vai trò)>, .... <mô tả>
```

**Không** đưa thành phố, địa chỉ, nhà tổ chức vào. Các thông tin này giống nhau giữa nhiều sự kiện nên lấn át nội dung. Đo với e5-small:

| Đoạn chữ đem mã hóa | Tìm kiếm (vector) MRR@10 | Liên quan: cùng thể loại | Liên quan: cùng thành phố |
|---|---|---|---|
| Đủ: tên, thể loại, thành phố, địa chỉ, nhà tổ chức, khách mời, mô tả | 0.952 | 60.0% | 55.5% |
| Bỏ địa chỉ, nhà tổ chức | 0.976 | 65.5% | 49.0% |
| **Tên, thể loại, khách mời, mô tả (đang dùng)** | **0.976** | **72.6%** | **35.2%** |
| Bỏ cả thể loại | 0.976 | 66.5% | 34.5% |

Ví dụ thật trước và sau khi sửa: user mua vé "Tây Đô SoundFest" (lễ hội âm nhạc ở Cần Thơ). Trước đây được gợi ý đua xe đạp, hội thảo nông nghiệp, fintech, toàn là sự kiện **ở Cần Thơ**. Sau khi sửa thì được gợi ý Monsoon Music Festival, Đen Vâu, Anh Trai Say Hi, tức là các sự kiện **âm nhạc**.

Tên thể loại chỉ là chữ giúp model hiểu ngữ cảnh, **không có luật "cùng thể loại thì gợi ý"**.

## 3. Lưu vector: RAM và file `.npz`, không dùng cơ sở dữ liệu vector

- Vector nằm trong 1 ma trận numpy trên RAM, lưu thêm ra `log_data/vectors/event_vectors.npz` để khởi động lại không phải mã hóa lại.
- So 1 vector với tất cả sự kiện = 1 phép nhân ma trận (vector đã chuẩn hóa nên tích vô hướng chính là cosine). Vài nghìn sự kiện mất dưới 1 ms.
- ChromaDB, pgvector hay FAISS chỉ cần khi có hàng triệu vector. Ở quy mô EventHub, chúng chỉ làm thêm việc cài đặt mà không nhanh hơn.
- File vector ghi kèm tên 2 model và phiên bản cách ghép chữ. Đổi bất kỳ thứ nào thì vector tự được tạo lại hết.
- **Có 2 không gian vector:** `search` (vector của model tìm kiếm, dùng cho `/search`) và `related` (vector của model gợi ý liên quan). Mỗi không gian là một dict `event_id -> vector`. Khi tìm, các vector được ghép thành ma trận một lần, kho thay đổi thì ghép lại.

## 4. Cập nhật vector khi admin / nhà tổ chức thêm hoặc sửa sự kiện

Log thay đổi sự kiện đi qua **DB** (nhẹ, ít), log user đi qua **stream** (nhiều, nặng). Đây đúng là định hướng ban đầu của dự án.

```
Admin/nhà tổ chức sửa sự kiện, khách mời, loại vé
  → backend (AiOutboxService.logEventOutbox, chung transaction với việc lưu sự kiện) ghi event_ai_sync_logs (status = PENDING; sửa nhiều lần liên tiếp tự gộp thành 1 dòng)
  → thread vector_sync_service (trong process API) cứ 5 giây đọc các dòng PENDING
  → chỉ mã hóa lại đúng các sự kiện đó, cập nhật ma trận, lưu file
  → đánh dấu PROCESSED, nhưng CHỈ khi updated_at chưa đổi
```

- **Không bỏ sót lần sửa:** nếu sự kiện bị sửa thêm lần nữa trong lúc đang mã hóa, `updated_at` đã đổi nên dòng log vẫn là PENDING, và lần sau sẽ mã hóa lại.
- **Không mất việc khi tắt ngang:** lưu file vector xong mới đánh dấu PROCESSED.
- **Sự kiện bị xóa:** có dòng log nhưng không còn trong DB thì xóa vector.
- **Lần đầu chạy** (chưa có file vector, hoặc đổi model): mã hóa toàn bộ sự kiện. 62 sự kiện mất khoảng 4 giây.
- **Đã chạy thử thật:** sửa sự kiện 12 thì log chuyển PENDING → PROCESSED sau vài giây, đúng 1 vector được tạo lại.
- Model chỉ nạp 1 lần, trong process API, dùng chung cho tìm kiếm và cho thread cập nhật vector.
- Xem trạng thái: `GET /vector-status` (số sự kiện đã có vector, số sự kiện đang chờ).

## 5. Gợi ý liên quan và tìm kiếm

### Mean-centering cho so sánh sự kiện với sự kiện

Khi đo độ giống giữa mọi cặp sự kiện bằng vector gốc của e5-small, **cosine của mọi cặp đều nằm trong 0.78 đến 0.95** (trung bình 0.85). Lý do là các sự kiện seed viết theo cùng một khuôn ("... 2026", "đại nhạc hội", "quy tụ...", "Thể loại: ..."), nên vector nào cũng có một phần chung rất lớn. Hệ quả là sự kiện "cùng loại" và "khác loại" có điểm sát nhau. Nghiên cứu gọi hiện tượng này là *anisotropy* của sentence embedding.

Cách xử lý khi dùng model họ e5 cho gợi ý liên quan (ý tưởng "All-but-the-Top", Mu & Viswanath, ICLR 2018):
```
vector_trung_bình = trung bình vector của tất cả sự kiện
vector_đã_trừ(e)  = chuẩn_hóa(vector(e) − vector_trung_bình)
```
- Chỉ dùng cho **so sự kiện với sự kiện** (gợi ý liên quan, sự kiện giống). Tìm kiếm vẫn dùng vector gốc, vì câu tìm kiếm có phân bố khác vector sự kiện.
- Mỗi khi thêm, sửa hoặc xóa sự kiện thì tính lại vector trung bình và cả ma trận (vài nghìn sự kiện mất vài ms).
- **Model MiniLM (đang dùng cho gợi ý liên quan) không cần bước này:** cosine của nó đã trải rộng (0.02 đến 0.88), và trừ trung bình còn làm nó giảm nhẹ (81.0% xuống 79.0%). Vì vậy dịch vụ không dùng bước này nữa, chỉ còn đo trong `e2e_test/embedding_models/evaluate_search.py` để so sánh.
- Ví dụ "giống sự kiện EDM 12": với e5-small, mọi kết quả đều có cosine khoảng 0.90 nên khó phân biệt. Với MiniLM, EDM Đà Nẵng đứng đầu với 0.69, tách hẳn khỏi các kết quả sau (0.56, 0.45).

### `GET /recommend/feed`: mục "Gợi ý cho bạn" (giống sở thích của user)
```
sự kiện gốc: 6 sự kiện điểm yêu thích cao nhất (mới mua: trọng số 1, còn lại: điểm / điểm cao nhất)
điểm giống(e) = Σ trọng_số_gốc × cosine(vector_liên_quan(gốc), vector_liên_quan(e)) / Σ trọng_số_gốc
vector_liên_quan = vector của model gợi ý liên quan (MiniLM)
```
Tính 1 lần nhân ma trận (mọi sự kiện × các gốc), xếp giảm dần, bỏ các sự kiện đã lấy ở part trước nên mỗi lần bấm "Xem thêm" ra sự kiện mới, giống ít dần. Chỉ giữ sự kiện chưa kết thúc. Bỏ ra: sự kiện gốc, sự kiện đã mua, sự kiện bị điểm âm.

### `GET /recommend/similar/{event_id}`: giống 1 sự kiện
Dùng cho mục "Có thể bạn cũng thích" ở trang chi tiết sự kiện. Lấy các sự kiện có cosine (trên vector của model gợi ý liên quan) lớn nhất với sự kiện đó, chưa kết thúc.

### `GET /search?q=...`: tìm bằng chữ (hybrid search)
```
Bảng 1 (vector): cosine(vector câu tìm kiếm, vector sự kiện), lấy 50 sự kiện đầu
Bảng 2 (từ khóa): full-text PostgreSQL, khớp ít nhất 1 từ (giống BM25), lấy 50 sự kiện đầu
Gộp bằng RRF có trọng số: điểm(e) = 3 / (60 + hạng trong bảng 1) + 1 / (60 + hạng trong bảng 2)
Chỉ giữ sự kiện chưa kết thúc
```
- **RRF (Reciprocal Rank Fusion, Cormack và cộng sự, 2009)** chỉ dùng thứ hạng nên không phải cân hai thang điểm khác nhau. Đây là cách gộp mặc định của hybrid search trong Elasticsearch, OpenSearch và Azure AI Search, k = 60 là giá trị mặc định của chúng.
- **Trọng số vector 3, từ khóa 1:** full-text PostgreSQL tách tiếng Việt theo âm tiết ("ứng dụng" thành "ứng", "dụng"), nên hay khớp nhầm. Ví dụ "lập trình React và ứng dụng di động" bị các hội thảo AI có chữ "ứng dụng" chen lên trước. Vì vậy từ khóa chỉ đóng vai trò phụ. Elasticsearch và Azure AI Search cũng hỗ trợ đặt trọng số cho từng bảng.
- **Vì sao vẫn giữ từ khóa** dù vector đơn thuần nhỉnh hơn trên bộ đánh giá: từ khóa bắt chính xác tên riêng, mã số, và **tìm ra ngay sự kiện vừa tạo** khi vector chưa kịp mã hóa.
- Kết quả kèm `vectorRank`, `keywordRank`, `searchScore` để kiểm tra vì sao sự kiện được xếp ở đó.
- Câu tìm kiếm được nhớ (cache 256 câu gần nhất), tìm lại thì không phải mã hóa lại. Mã hóa 1 câu mới mất khoảng 26 ms trên CPU.

## 6. Đánh giá bằng số liệu (`e2e_test/embedding_models/`)

Bộ đánh giá: **42 câu tìm kiếm** viết theo lời người dùng (không chép tên sự kiện, có cả câu gõ không dấu), mỗi câu có danh sách sự kiện đúng, trên **62 sự kiện** dữ liệu seed của backend. Chạy: `cd e2e_test/embedding_models; python evaluate_search.py` (tìm kiếm, so model) và `python test_related_personas.py` (7 người dùng giả lập). Phương pháp chi tiết: `e2e_test/embedding_models/README.md`.

**Tìm kiếm (model e5-small, đang dùng):**

| Cách tìm | Recall@5 | MRR@10 | nDCG@10 |
|---|---|---|---|
| Chỉ từ khóa (PostgreSQL full-text) | 0.879 | 0.893 | 0.889 |
| Chỉ vector (embedding) | **0.976** | **0.976** | **0.970** |
| Lai RRF trọng số 1:1 | 0.970 | 0.945 | 0.948 |
| **Lai RRF trọng số 3:1 (đang dùng)** | **0.976** | 0.964 | 0.963 |

**So sánh model (cùng cách ghép chữ):**

| Model | Tìm bằng vector: Recall@5 / MRR@10 | Liên quan: cùng thể loại (vector gốc / đã trừ trung bình) | Mã hóa 1 câu |
|---|---|---|---|
| **multilingual-e5-small** (đang dùng cho tìm kiếm) | **0.976 / 0.976** | 72.6% / 75.2% | 26 ms |
| multilingual-e5-base | 0.929 / 0.931 | 71.9% / 74.2% | 60 ms |
| **paraphrase-multilingual-MiniLM-L12-v2** (đang dùng cho gợi ý liên quan) | 0.940 / 0.862 | **81.0%** / 79.0% | 25 ms |
| BAAI/bge-m3 | không chạy được trên máy thử (thiếu RAM) | | |

**Kiểm tra với 7 người dùng giả lập** trên DB thật (35 sự kiện còn mở bán). Mỗi người xem, đặt hoặc mua vài sự kiện, chạy đúng công thức điểm, rồi đếm trong 6 gợi ý liên quan có bao nhiêu sự kiện đúng chủ đề:

| Người dùng | e5-small gốc | e5-small + trừ trung bình | **MiniLM gốc (đang dùng)** |
|---|---|---|---|
| Fan EDM (xem 2 sự kiện EDM) | 2/6 | 3/6 | 2/6 |
| Dân chạy bộ (mua vé marathon) | 5/6 | 5/6 | 5/6 |
| Dân công nghệ AI | 4/6 | 4/6 | 5/6 |
| Tín đồ ẩm thực (chỉ còn 3 sự kiện ẩm thực mở bán) | 3/6 | 3/6 | 3/6 |
| Yêu nghệ thuật (mua vé triển lãm) | 4/6 | 4/6 | 3/6 |
| Thích nhạc nhẹ | 4/6 | 4/6 | **6/6** |
| Khởi nghiệp | 2/6 | 3/6 | 2/6 |
| **Tổng** (tối đa làm được: 33, vì có chủ đề còn ít sự kiện mở bán) | 24 | 26 | 26 |

Trên 7 người dùng, MiniLM và e5-small có trừ trung bình ngang nhau (26/42). Trên toàn bộ 62 sự kiện thì MiniLM hơn rõ (81.0% so với 75.2%), nên dự án chọn MiniLM cho gợi ý liên quan.

- Chủ đề riêng biệt (chạy bộ, ẩm thực, nghệ thuật, công nghệ) cho kết quả tốt: các sự kiện cùng chủ đề còn mở đều lên đầu.
- Âm nhạc và khởi nghiệp, vốn hay lẫn với chủ đề khác, vẫn là điểm yếu: vẫn có triển lãm, eSports chen vào gợi ý của fan EDM.
- Khi một chủ đề hết sự kiện mở bán, hàm vẫn lấy thêm sự kiện khác cho đủ số lượng.

Nhận xét:
- Vector tìm tốt hơn hẳn từ khóa, nhất là với câu hỏi diễn đạt khác chữ trong sự kiện ("chạy bộ ngắm biển" ra các giải marathon ven biển).
- e5-small tìm kiếm tốt hơn MiniLM rõ rệt (MRR 0.976 so với 0.862). MiniLM lại gom sự kiện cùng chủ đề mạnh hơn (81% so với 72.6%), vì nó được huấn luyện để so độ giống câu. Vì vậy dự án dùng **cả 2**, mỗi model cho việc nó làm tốt nhất, đổi lại process API tốn khoảng 1.1 GB RAM thay vì 0.6 GB.
- Model lớn hơn chưa chắc tốt hơn: e5-base (768 chiều) kém e5-small (384 chiều) trên dữ liệu sự kiện ngắn của dự án.
- "Cùng thể loại" chỉ là **thước đo gián tiếp** cho gợi ý liên quan (thể loại dùng làm đáp án để chấm, không dùng để gợi ý). Một vài sự kiện seed còn gắn sai thể loại (ví dụ sự kiện 75 "Tech & AI Summit" ghi là Thể thao).

**Hạn chế cần nói khi trình bày:**
- Bộ đánh giá nhỏ (42 câu, 62 sự kiện) và do chính dự án soạn. Khác biệt 0.01 tương đương 1 câu hỏi, chưa đủ để kết luận chắc chắn.
- Trọng số RRF 3:1, cách ghép chữ và tiền tố đều được chọn dựa trên chính bộ đánh giá này, nên số liệu có thể lạc quan hơn thực tế. Muốn chặt chẽ hơn thì cần thêm bộ câu hỏi mới để kiểm tra lại.
- Full-text của PostgreSQL chưa xử lý gõ không dấu (cần extension `unaccent`). Câu gõ không dấu hiện chủ yếu dựa vào vector.

## 7. Tham khảo
- Wang và cộng sự, "Multilingual E5 Text Embeddings: A Technical Report" (2024), và hướng dẫn dùng tiền tố trên trang model `intfloat/multilingual-e5-small`.
- Cormack, Clarke, Buettcher, "Reciprocal Rank Fusion outperforms Condorcet and individual Rank Learning Methods" (SIGIR 2009).
- Tài liệu hybrid search và RRF của Elasticsearch, OpenSearch, Azure AI Search (k = 60, có trọng số cho từng bảng).
- Chen và cộng sự, "BGE M3-Embedding" (2024), cho lựa chọn `BAAI/bge-m3` khi có máy mạnh.
- Mu, Viswanath, "All-but-the-Top: Simple and Effective Postprocessing for Word Representations" (ICLR 2018), cho kỹ thuật trừ vector trung bình.
