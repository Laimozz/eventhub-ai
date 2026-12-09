# Test hiệu năng: ghi log user thẳng vào DB và ghi log kiểu stream

## 1. Ý tưởng

Code cũ ghi **mỗi hành vi của user** (xem, bấm, đặt vé) thẳng vào PostgreSQL ngay trong request: mở kết nối, `INSERT`, `COMMIT`. Khi nhiều user cùng thao tác, DB phải ghi xuống ổ đĩa liên tục nên request bị xếp hàng rồi timeout.

Cách mới (stream): API chỉ **bỏ log vào hàng đợi RAM rồi trả lời ngay**. Một thread gom log thành lô ghi ra file, còn `workers/interaction_score_worker.py` đọc file lô để tính điểm yêu thích. Log user không ghi vào DB.

**Giả thuyết cần kiểm chứng:**
1. Ghi log thẳng vào DB sẽ bị timeout khi tải tăng.
2. Cách stream vẫn trả lời nhanh ở cùng mức tải đó.
3. Cách stream vẫn **tính đúng** dữ liệu (không mất log, điểm từng user đúng).

Để công bằng, bài test có thêm một biến thể **cách cũ có pool kết nối**, nhằm trả lời câu hỏi "sao không dùng pool cho nhanh?".

| | Cách cũ (`old_db_server.py`) | Cách cũ có pool (`old_db_pool_server.py`) | Cách mới (`ai_service/main.py` + `workers/interaction_score_worker.py`) |
|---|---|---|---|
| Nhận 1 log | mở kết nối DB mới, `INSERT`, `COMMIT`, đóng kết nối (giống code cũ) | mượn kết nối có sẵn trong pool (20 kết nối), `INSERT`, `COMMIT` | bỏ vào hàng đợi RAM rồi trả lời ngay |
| Lưu và tính điểm | ngay trong request | ngay trong request | thread ghi file lô, worker tính điểm sau |

Hai server cách cũ chỉ dùng để so sánh, không dùng trong dự án.

## 2. Phương pháp

**Dữ liệu và tải**
- Cùng **một chuỗi request** (seed ngẫu nhiên cố định) được bắn vào cả 3 server: 500 user giả, 60 sự kiện, `view_seconds` ngẫu nhiên.
- **Tăng dần tải:** 50, 200, 600, 1000, 1500 request/giây, mỗi mức 20 giây, nghỉ 5 giây giữa các mức.
- **Bắn theo lịch cố định (open-loop):** request thứ i được gửi đúng giây thứ i / tốc độ, không chờ request trước trả lời, giống nhiều user bấm cùng lúc. Máy bắn tải mở tối đa 100 kết nối, giống pool HTTP của backend khi gọi dịch vụ AI.
- **Thời gian trả lời tính từ lúc lẽ ra phải gửi** (theo lịch), nên thời gian request phải xếp hàng cũng được tính. Cách đo này tránh lỗi "coordinated omission", là lỗi đo hay gặp khi máy bắn tải chờ server rảnh rồi mới gửi.
- Quá **2 giây** chưa trả lời thì tính là **timeout**.

**Đo lường**

| Đo | Công cụ |
|---|---|
| Thời gian trả lời từng request (p50, p95, p99, max), số timeout, số lỗi | `aiohttp` + `time.perf_counter` (`load_generator.py`) |
| Máy bắn tải có bị quá tải không (gửi trễ so với lịch) | cột "client lag" |
| CPU, RAM của server và worker, CPU cả máy | `psutil` (`resource_monitor.py`), 0.5 giây đo 1 lần |
| Số kết nối đang mở tới DB | `pg_stat_activity` của PostgreSQL |
| Biểu đồ, báo cáo | `matplotlib` (`make_report.py`) |

- **p50 / p95 / p99**: 50% / 95% / 99% request trả lời nhanh hơn số này. p95 và p99 cho thấy những user phải chờ lâu nhất.
- Mỗi mức còn có **p95 theo từng giây**, để phân biệt "quá tải" (thời gian chờ tăng đều không dừng) với "giật tạm thời" (lên rồi tự xuống).

**Kiểm tra dữ liệu đúng hay sai**
- Cách cũ: đếm số dòng thật sự có trong bảng log.
- Cách mới: chờ worker xử lý hết, đếm số log trong các file lô đã xử lý, rồi **tự tính lại điểm của từng user** từ các request thành công (đúng công thức, kể cả luật chống F5) và so với điểm worker đã ghi vào bảng `user_event_scores` trong DB test (cho phép lệch 0.1%).

**Môi trường test**
- Test tự tạo database riêng **`eventhub_e2e_test`**, không đụng vào `eventhub_db`.
- Server stream chạy với `EMBEDDING_ENABLED=0` (tắt phần vector sự kiện) để chỉ đo phần ghi log.

## 3. Cách chạy

Cần PostgreSQL đang chạy (giống `ai_service`, mặc định `localhost:5433`, user `postgres`).

```
pip install aiohttp psutil matplotlib requests
cd e2e_test/log_stream_performance
python run_e2e_test.py
```

Test tự bật và tắt các server và worker, chạy khoảng 8 đến 10 phút. Mọi con số (mức tải, số giây mỗi mức, timeout, số user giả...) nằm trong `test_config.py`.

**Kết quả nằm ở `results/<thời gian chạy>/`:**

| File | Nội dung |
|---|---|
| `report.html` | **Báo cáo để trình bày**: kết luận, bảng số liệu, biểu đồ, kiểm tra dữ liệu (mở bằng trình duyệt) |
| `summary.json` | Số liệu tóm tắt từng mức tải |
| `requests_*.csv` | Từng request: thời gian trả lời, trạng thái (mở bằng Excel) |
| `resource_*.csv` | CPU, RAM, số kết nối DB theo thời gian |
| `chart_*.png` | Các biểu đồ |
| `*.log` | Output của server và worker (xem khi có lỗi) |

## 4. Kết quả lần chạy thử

Máy 8 nhân, Windows, server + PostgreSQL + máy bắn tải chạy chung 1 máy.

**Giới hạn tối đa đo riêng** (gửi liên tục, giữ kết nối): cách cũ khoảng **20** req/s, cách cũ có pool khoảng **1350** req/s, cách mới khoảng **1980** req/s.

| Mức tải | Cách cũ | Cách cũ có pool | Cách mới (stream) |
|---|---|---|---|
| 50 req/s | 100%, p95 198 ms | 100%, p95 20 ms | 100%, p95 17 ms |
| 200 req/s | **3.6%** (3855 timeout) | 100%, p95 17 ms | 100%, p95 14 ms |
| 600 req/s | **0%** | 100%, p95 33 ms | 100%, p95 17 ms |
| 1000 req/s | **0%** | 100%, p95 44 ms | 100%, p95 1689 ms (khựng 8 giây, xem mục 5) |
| 1500 req/s | **0%** | **87.7% (3698 timeout)**, p50 1137 ms, p95 2010 ms | **100%**, p50 32 ms, p95 432 ms |

Kiểm tra dữ liệu cách mới: **67050/67050 log** được worker xử lý, **điểm của cả 500 user khớp đúng** với điểm tự tính lại, worker tính xong ngay khi ngừng bắn tải.

p95 theo từng giây ở mức 1500 req/s:
- Pool: 206, 318, 385, 437, 505, 839, ..., 1611, 1769, 1888, 2038, 2080 ms. **Tăng đều không dừng**, đây là dấu hiệu quá tải: request đến nhanh hơn khả năng xử lý, hàng đợi dài mãi rồi bị timeout.
- Stream: lúc lên lúc xuống trong khoảng 23 đến 648 ms, **tự hồi phục**, không bị dồn hàng.

**Luận điểm cho báo cáo:**
1. **Ghi log thẳng vào DB như code cũ chỉ chịu được khoảng 20 log/giây.** Từ 200 log/giây gần như 100% bị timeout.
2. **Dùng pool kết nối giúp nhiều, nhưng vẫn chạm trần khoảng 1350 log/giây.** Ở 1500 log/giây có 12.3% request bị timeout, và con số này sẽ tăng nếu tải kéo dài, vì hàng đợi không bao giờ giảm.
3. **Cách stream chịu được 1500 log/giây với 100% thành công**, giới hạn đo được khoảng 1980 log/giây (cao hơn pool khoảng 47%). Lý do mang tính kiến trúc: hàm nhận log không phải chờ DB nên dùng được `async def`. Bên DB bắt buộc phải chờ `COMMIT` nên không làm vậy được.
4. **API nhận log của stream không dùng kết nối DB nào** (chỉ worker ghi điểm theo lô), còn pool giữ 20 kết nối và ghi hơn 65 nghìn dòng vào DB chỉ trong vài phút test.

**Cập nhật 29/11/2026: thêm xác thực JWT cho `POST /log`.** Server cách mới giờ bắt mỗi request có JWT hợp lệ
(như frontend thật, `user_id` lấy từ token). Máy bắn tải tạo sẵn 1 JWT cho mỗi user test (`e2e_test/jwt_test_helper.py`).
Server cách cũ giữ nguyên, không kiểm tra gì, nên phần so sánh còn thiên vị cho cách cũ.

| Lần chạy | Cách mới ở 1500 req/s |
|---|---|
| Chưa có JWT | 100%, p95 161 ms |
| Có JWT, kiểm tra chữ ký mỗi request, đọc token bằng tham số `Cookie(...)` / `Header(...)` | **50%** (15018 timeout) |
| Thêm bảng nhớ kết quả theo token (`lru_cache`) | **57%** |
| Đọc token thẳng từ `request`, bỏ `response_model` riêng ở `/log` (đang dùng) | **100%**, p95 191 ms, điểm đúng 500/500 user |

Đo riêng trong process (`httpx` gọi thẳng app): kiểm tra chữ ký HS256 khoảng 81 micro giây, tra bảng nhớ 0,5 micro giây;
khai báo `Cookie(...)` + `Header(...)` làm tham số tốn thêm khoảng 55 micro giây mỗi request; `response_model` khoảng 25.
Ở 1500 request/giây, mỗi 100 micro giây thêm vào là thêm 15% CPU của 1 nhân, đủ làm server quá tải.

**Cập nhật 02/12/2026: điểm yêu thích chuyển từ file JSON sang PostgreSQL.** Worker vẫn đọc file lô như cũ,
nhưng ghi điểm vào bảng `user_event_scores` và `user_score_states` (`ai_service/repositories/interaction_score_repository.py`).
API `/log` vẫn không chạm DB, chỉ worker ghi DB, cứ `SCORE_SAVE_SECONDS` giây 1 lần.

| Lần chạy | Cách mới ở 1500 req/s |
|---|---|
| Điểm lưu file JSON (trước đây) | 100%, p95 212 ms |
| DB, mỗi lần ghi: đọc lại điểm mọi user, xóa rồi ghi lại toàn bộ khoảng 21 nghìn dòng | **35%**, CPU máy 100% |
| DB, giữ điểm trên RAM, chỉ ghi dòng đã đổi (UPSERT), 1 giao dịch mỗi lần (đang dùng) | **100%, p95 67 ms**, điểm đúng 500/500 user |

Bài học: cái làm cách stream nhanh là hàng đợi và gom lô, không phải file JSON.
Ghi DB đúng cách (gom lô, chỉ ghi phần thay đổi) còn nhanh hơn ghi file.

## 5. Hạn chế và điều cần nói thật

- **Dưới khoảng 1000 req/s, pool và stream gần như ngang nhau** về thời gian trả lời. Khác biệt chỉ lộ ra khi tải vượt khả năng của pool.
- **Ở 1000 req/s, cách stream có một đoạn khoảng 8 giây bị khựng** (p95 lên khoảng 1.7 giây) rồi tự hồi phục, không có request nào bị timeout. Lúc đó máy bắn tải cũng gửi trễ (client lag lên 356 ms), nên nhiều khả năng cả máy bị giật. File `resource_*.csv` giúp kiểm tra nguyên nhân ở các lần chạy sau.
- Server, PostgreSQL và máy bắn tải chạy chung một máy, nên số tuyệt đối phụ thuộc máy và những gì máy đang chạy. Điều cần chứng minh là **xu hướng**. Nên chạy 2 đến 3 lần và trình bày lần tiêu biểu.
- Cách cũ trong test chỉ có một câu `INSERT`. Code cũ thật còn `UPDATE` thêm bảng `ai_recommendation_logs`, nên ngoài thực tế cách cũ còn chậm hơn.
- Cách mới cũng có giới hạn: vượt quá khả năng của 1 process uvicorn thì cũng chậm. Khi đó có thể chạy nhiều process, vì phần nhận log không phụ thuộc DB.
- **Bài test đã phát hiện 2 lỗi thật của worker, đã sửa:**
  1. Trên Windows, đổi tên file điểm thỉnh thoảng bị chặn, làm một thread worker chết. Bây giờ worker thử lại và thread không chết.
  2. Ghi lại file của từng user sau mỗi lô làm Windows Defender (`MsMpEng.exe`) ăn tới gần 300% CPU. Bây giờ worker giữ điểm trên RAM, cứ `SCORE_SAVE_SECONDS` giây mới ghi file một lần. Trước khi sửa, cách stream bị timeout ở 200 req/s.

  Khi trình bày, nên tắt Docker/WSL (`vmmem` chiếm khoảng 2 GB RAM và 1 nhân CPU).

## 6. Các file

| File | Việc làm |
|---|---|
| `run_e2e_test.py` | Chạy toàn bộ bài test: bật/tắt server, bắn tải từng mức, kiểm tra dữ liệu, gọi viết báo cáo |
| `test_config.py` | Mọi con số cấu hình của bài test |
| `load_generator.py` | Máy bắn tải: gửi request đúng lịch, ghi lại thời gian trả lời |
| `resource_monitor.py` | Đo CPU, RAM, số kết nối DB theo thời gian |
| `make_report.py` | Vẽ biểu đồ, viết `report.html` |
| `old_db_server.py` | Server cách cũ (mỗi log 1 kết nối DB mới) |
| `old_db_pool_server.py` | Server cách cũ có pool kết nối |
