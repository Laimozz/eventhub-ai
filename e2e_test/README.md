# E2E test: ghi log thẳng vào DB và ghi log kiểu stream

Mục đích: dùng **cùng 1 chuỗi request**, tăng dần số request mỗi giây, để so sánh 3 cách:

| | Cách cũ (`old_db_server.py`) | Cách cũ có pool (`old_db_pool_server.py`) | Cách mới (`ai_service/main.py` + `worker.py`) |
|---|---|---|---|
| Nhận 1 log | mở kết nối DB mới, `INSERT`, `COMMIT`, đóng kết nối (giống code cũ) | mượn kết nối có sẵn trong pool, `INSERT`, `COMMIT` | bỏ vào hàng đợi RAM rồi trả lời ngay |
| Lưu và tính điểm | ngay trong request | ngay trong request | thread ghi file lô, worker tính điểm sau |

Hai server cách cũ chỉ để so sánh khi bảo vệ đồ án, không dùng trong dự án. Cách có pool dùng để trả lời câu hỏi "sao không dùng pool kết nối cho nhanh?".

## Kết quả lần chạy thử (máy 8 nhân, Windows, server + PostgreSQL + máy bắn tải chung 1 máy)

| Mức tải | Cách cũ | Cách cũ có pool | Cách mới (stream) |
|---|---|---|---|
| 20 req/s | 45.5% thành công, p95 2312 ms | 100%, p95 31 ms | 100%, p95 31 ms |
| 50 req/s | 3.0% | 100%, p95 30 ms | 100%, p95 30 ms |
| 100 req/s | 0% | 92.1% (79 timeout), p95 2120 ms | 100%, p95 30 ms |
| 200 req/s | 0% | 100%, p95 113 ms | 100%, p95 845 ms |

Kiểm tra dữ liệu cách mới: 3750/3750 log được worker xử lý, **điểm của cả 500 user khớp đúng** với điểm tự tính lại. Worker tính xong 5 giây sau khi ngừng bắn tải.

Đọc kết quả cho đúng:
- **Cách cũ (mỗi log mở 1 kết nối) sập ngay từ 20 req/s.** Đây là cách code cũ đang làm, chứng minh rõ ghi log user thẳng vào DB sẽ bị timeout.
- **Cách có pool chịu được tốt hơn nhiều**, nhưng vẫn có lúc bị timeout (mức 100 req/s), mỗi log vẫn chiếm 1 kết nối DB và 1 lần COMMIT. Kết quả của cách này dao động giữa các lần chạy.
- **Cách mới không có timeout ở mọi mức**, không dùng kết nối DB nào cho log user, nên DB được để dành cho việc khác (đặt vé, thanh toán). p95 ở 200 req/s tăng lên vì máy chạy thử bị quá tải (xem phần lưu ý), nhưng vẫn dưới giới hạn 2 giây.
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
