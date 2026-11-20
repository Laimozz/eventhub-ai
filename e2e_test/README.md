# E2E test: ghi log thẳng vào DB và ghi log kiểu stream

Mục đích: dùng **cùng 1 chuỗi request**, tăng dần số request mỗi giây, để so sánh 3 cách:

| | Cách cũ (`old_db_server.py`) | Cách cũ có pool (`old_db_pool_server.py`) | Cách mới (`ai_service/main.py` + `worker.py`) |
|---|---|---|---|
| Nhận 1 log | mở kết nối DB mới, `INSERT`, `COMMIT`, đóng kết nối (giống code cũ) | mượn kết nối có sẵn trong pool, `INSERT`, `COMMIT` | bỏ vào hàng đợi RAM rồi trả lời ngay |
| Lưu và tính điểm | ngay trong request | ngay trong request | thread ghi file lô, worker tính điểm sau |

Hai server cách cũ chỉ để so sánh khi bảo vệ đồ án, không dùng trong dự án. Cách có pool dùng để trả lời câu hỏi "sao không dùng pool kết nối cho nhanh?".

## Kết quả 2 lần chạy thử (máy 8 nhân, Windows, server + PostgreSQL + máy bắn tải chung 1 máy)

**Lần 2 (đã tắt bớt Docker, máy rảnh hơn):**

| Mức tải | Cách cũ | Cách cũ có pool | Cách mới (stream) |
|---|---|---|---|
| 20 req/s | 81% thành công | 100%, p95 25 ms | 100%, p95 25 ms |
| 50 req/s | 100%, p95 179 ms | 100%, p95 25 ms | 100%, p95 24 ms |
| 100 req/s | **27%** | 100%, p95 22 ms | 100%, p95 18 ms |
| 200 req/s | **7%** | 100%, p95 22 ms | 100%, p95 20 ms |

**Lần 1 (Docker/WSL đang chạy, máy quá tải):** cách cũ 45% thành công ở 20 req/s và 0% từ 100 req/s. Cách có pool bị 79 timeout ở 100 req/s. Cách stream thành công 100% ở mọi mức, nhưng p95 lên 845 ms ở 200 req/s.

Kiểm tra dữ liệu cách mới (cả 2 lần): 3750/3750 log được worker xử lý, **điểm của cả 500 user khớp đúng** với điểm tự tính lại.

Đọc kết quả cho đúng:
- **Cách cũ (mỗi log mở 1 kết nối, đúng như code cũ) bị timeout nặng** ở cả 2 lần chạy. Đây là điều bài test chứng minh rõ nhất.
- **Cách có pool và cách stream gần như HÒA nhau** về thời gian trả lời khi máy rảnh. Ở mức tải này, giới hạn chung của cả 2 là server Python (uvicorn), chưa phải DB. Vì vậy **không nên nói stream nhanh hơn pool** khi trình bày.
- Điểm hơn thật của stream so với pool, mà bảng trên chưa đo:
  1. **Không dùng kết nối DB nào cho log user.** Pool giữ 20 kết nối và ghi mọi dòng log vào DB, giành DB với việc đặt vé, thanh toán.
  2. **Điểm đã được tính sẵn.** Với cách ghi DB, mỗi lần gợi ý phải đọc lại toàn bộ log của user từ bảng log (bảng phình to rất nhanh) rồi mới tính điểm.
- Kết quả thay đổi theo máy và theo việc máy đang chạy gì khác. Nên chạy 2 đến 3 lần và trình bày lần tiêu biểu.

## Cách chạy

Cần PostgreSQL đang chạy (giống `ai_service`, mặc định `localhost:5433`, user `postgres`).

```
pip install aiohttp psutil matplotlib requests
cd e2e_test
python run_e2e_test.py
```

- Bài test tự tạo database riêng **`eventhub_e2e_test`**, không đụng vào `eventhub_db`.
- Test tự bật và tắt server, worker. Bạn không cần mở cửa sổ nào khác.
- Thời gian chạy khoảng 3 đến 4 phút.

## Kết quả: `results/<thời gian chạy>/`

| File | Nội dung |
|---|---|
| `report.html` | **Báo cáo để trình bày**: kết luận, bảng số liệu, biểu đồ, kiểm tra dữ liệu (mở bằng trình duyệt) |
| `summary.json` | Số liệu tóm tắt từng mức tải |
| `requests_old_db.csv`, `requests_stream.csv` | Từng request: thời gian trả lời, trạng thái (mở bằng Excel) |
| `chart_*.png` | Các biểu đồ |
| `*.log` | Output của server và worker (xem khi có lỗi) |

## Đo những gì, bằng công cụ nào

| Đo | Công cụ |
|---|---|
| Thời gian trả lời từng request, số timeout, số lỗi | `aiohttp` (máy bắn tải, file `load_generator.py`) |
| CPU, RAM của server và worker | `psutil` (file `resource_monitor.py`) |
| Số kết nối đang mở tới DB | `pg_stat_activity` của PostgreSQL |
| Dữ liệu có đúng không | Đếm số dòng trong DB (cách cũ). Tự tính lại điểm từng user rồi so với file điểm của worker (cách mới) |
| Biểu đồ, báo cáo | `matplotlib` (file `make_report.py`) |

Các chỉ số trong báo cáo:
- **p50 / p95 / p99**: 50% / 95% / 99% request trả lời nhanh hơn số này. p95 và p99 cho thấy những user phải chờ lâu nhất.
- **Thời gian trả lời tính từ lúc lẽ ra phải gửi** (theo lịch). Vì vậy request phải xếp hàng chờ server thì thời gian xếp hàng cũng được tính, đúng với cảm nhận của user.
- **Máy bắn tải gửi trễ p95**: nếu số này nhỏ thì máy bắn tải không bị quá tải, kết quả đo là của server.

## Chỉnh mức tải

Mọi con số nằm trong `test_config.py`: các mức tải (`REQUEST_PER_SECOND_LEVEL_LIST`), số giây mỗi mức, giới hạn timeout (`REQUEST_TIMEOUT_SECONDS`), số user giả...

## Lưu ý khi trình bày

- Server, PostgreSQL và máy bắn tải chạy chung 1 máy, nên số tuyệt đối phụ thuộc máy. Điều cần chứng minh là **xu hướng**: cách cũ chậm dần rồi timeout khi tải tăng, cách mới vẫn trả lời nhanh và tính đúng điểm.
- Cách cũ trong test chỉ có 1 câu `INSERT`. Code cũ thật còn `UPDATE` thêm bảng `ai_recommendation_logs`, nên ngoài thực tế cách cũ còn chậm hơn.
- Cách mới cũng có giới hạn: khi số request vượt quá khả năng của 1 process uvicorn thì cũng sẽ chậm. Khi đó có thể chạy nhiều process, vì phần nhận log không phụ thuộc DB.
- **Trên máy chạy thử, Windows Defender (`MsMpEng.exe`) quét mọi file mới, ăn tới gần 300% CPU** khi worker ghi nhiều file nhỏ, và `vmmem` (WSL/Docker) chiếm thêm 1 nhân. Nhờ bài test này mà mình phát hiện và sửa worker: giữ điểm trên RAM, cứ `SCORE_SAVE_SECONDS` giây mới ghi file 1 lần. Trước khi sửa, cách mới bị timeout ở 200 req/s. Khi trình bày, nên tắt Docker/WSL. Nếu muốn, bạn có thể tự thêm thư mục `log_data` vào danh sách loại trừ của Windows Defender để kết quả ổn định hơn.
