# Cấu hình cho bài test so sánh: ghi log thẳng vào DB (cách cũ) và ghi log kiểu stream (cách mới)

# thư viện chuẩn Python: os - đường dẫn thư mục và biến môi trường
import os

# ====== THƯ MỤC ======
TEST_FOLDER = os.path.dirname(os.path.abspath(__file__))
# Thư mục này nằm ở e2e_test/log_stream_performance, nên thư mục dự án ở trên 2 cấp
PROJECT_FOLDER = os.path.dirname(os.path.dirname(TEST_FOLDER))
AI_SERVICE_FOLDER = os.path.join(PROJECT_FOLDER, "ai_service")
RUN_DATA_FOLDER = os.path.join(TEST_FOLDER, "run_data")   # log và điểm sinh ra khi chạy cách mới (xóa mỗi lần chạy)
RESULT_FOLDER = os.path.join(TEST_FOLDER, "results")      # kết quả đo, biểu đồ, báo cáo

# ====== SERVER ======
SERVER_HOST = "127.0.0.1"
OLD_SERVER_PORT = 8801       # server cách cũ: mỗi log mở kết nối DB mới, INSERT, COMMIT
STREAM_SERVER_PORT = 8802    # server cách mới: ai_service/main.py (hàng đợi RAM) + worker.py
OLD_POOL_SERVER_PORT = 8803  # server cách cũ có pool: dùng lại kết nối DB, nhưng vẫn INSERT + COMMIT từng log

# Số kết nối DB trong pool của old_db_pool_server.py
DB_POOL_SIZE = 20

# ====== DATABASE RIÊNG CHO TEST (không đụng vào eventhub_db) ======
TEST_DB_NAME = "eventhub_e2e_test"
DB_HOST = os.getenv("DB_HOST", "localhost")
DB_PORT = os.getenv("DB_PORT", "5433")
DB_USER = os.getenv("DB_USER", "postgres")
DB_PASSWORD = os.getenv("DB_PASSWORD", "123456")

# ====== MỨC TẢI ======
# Mỗi mức gửi đều đặn bấy nhiêu request mỗi giây, trong SECONDS_PER_LEVEL giây.
# Request được gửi theo lịch cố định, KHÔNG chờ request trước trả lời (giống nhiều user thật bấm cùng lúc).
# Các mức này chọn theo giới hạn đo được trên máy chạy thử (8 nhân, Windows, 1 process mỗi server):
#   cách cũ khoảng 20 req/s, cách cũ có pool khoảng 1350 req/s, cách mới khoảng 1980 req/s.
# Máy mạnh hơn thì tăng các số này lên.
REQUEST_PER_SECOND_LEVEL_LIST = [50, 200, 600, 1000, 1500]
SECONDS_PER_LEVEL = 20   # đủ lâu để thấy hàng đợi request dài dần khi server quá tải
PAUSE_BETWEEN_LEVEL_SECONDS = 5   # nghỉ giữa 2 mức để server xử lý nốt request còn dở
WARM_UP_REQUEST_COUNT = 50        # gửi trước vài request cho server "nóng máy", không tính vào kết quả

# Quá bấy nhiêu giây mà chưa có trả lời thì tính là TIMEOUT (giống backend/frontend chờ API)
REQUEST_TIMEOUT_SECONDS = 2.0

# Máy bắn tải mở tối đa bấy nhiêu kết nối cùng lúc (giống pool HTTP của backend khi gọi dịch vụ AI).
# Request nào chưa có kết nối rảnh thì phải chờ, thời gian chờ cũng được tính vào thời gian trả lời.
MAX_OPEN_CONNECTIONS = 100

# ====== DỮ LIỆU GIẢ ======
NUMBER_OF_TEST_USER = 500
NUMBER_OF_TEST_EVENT = 60
RANDOM_SEED = 2026   # cố định để 2 cách nhận đúng cùng 1 chuỗi request

# ====== ĐO TÀI NGUYÊN ======
MONITOR_INTERVAL_SECONDS = 0.5

# Cách mới: chờ worker xử lý hết log tối đa bấy nhiêu giây sau khi bắn tải xong
WORKER_FINISH_TIMEOUT_SECONDS = 180


def get_db_config(database_name):
    # Thông tin kết nối tới 1 database
    return {
        "host": DB_HOST,
        "port": int(DB_PORT),
        "database": database_name,
        "user": DB_USER,
        "password": DB_PASSWORD,
    }
