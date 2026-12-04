# E2E test của dịch vụ AI

Gồm 3 nhóm test độc lập, mỗi nhóm một thư mục, có README riêng trình bày ý tưởng, phương pháp, cách chạy và kết quả.

| Thư mục | Kiểm chứng điều gì | Chạy |
|---|---|---|
| [`log_stream_performance/`](log_stream_performance/README.md) | **Hiệu năng ghi log user:** ghi thẳng vào DB (cách cũ, có và không có pool) bị timeout khi tải tăng, còn ghi kiểu stream vẫn trả lời nhanh và tính đúng điểm | `cd log_stream_performance; python run_e2e_test.py` (khoảng 10 phút) |
| [`security/`](security/README.md) | **Bảo mật:** phân quyền API bằng JWT và key nội bộ (25 trường hợp: token giả, hết hạn, gửi log thay người khác, tự gửi "đã mua vé"...), 21 câu SQL tấn công chatbot (Row Level Security), luồng API chat với Gemini | `cd security; python test_api_auth.py`, phần chatbot xem README (chạy trên bản sao DB) |
| [`embedding_models/`](embedding_models/README.md) | **Chất lượng embedding:** tìm kiếm bằng chữ (Recall@5, MRR, nDCG), so sánh model, gợi ý liên quan với người dùng giả lập | `cd embedding_models; python evaluate_search.py`, rồi `python test_related_personas.py` |

Điều kiện chung: PostgreSQL đang chạy (mặc định `localhost:5433`, user `postgres`), DB `eventhub_db` có dữ liệu seed của backend.

Cả 3 nhóm test **không ghi gì vào dữ liệu thật**:
- Test hiệu năng dùng database riêng `eventhub_e2e_test`, và log, điểm sinh ra lúc chạy nằm trong `log_stream_performance/run_data/`.
- Test chatbot chạy trên bản sao `eventhub_chat_test`, tự từ chối chạy trên `eventhub_db`.
- Test embedding chỉ đọc sự kiện từ `eventhub_db`. Vector và điểm của user giả lập nằm trong `embedding_models/run_data/`.

Thư viện cần thêm cho test hiệu năng: `pip install aiohttp psutil matplotlib requests`. Test embedding dùng chung thư viện với `ai_service` (`requirements.txt`).
