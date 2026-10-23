import os

# Cấu hình kết nối PostgreSQL của dự án EventHub
DB_CONFIG = {
    "host": os.getenv("DB_HOST", "localhost"),
    "port": int(os.getenv("DB_PORT", 5433)),
    "database": os.getenv("DB_NAME", "eventhub_db"),
    "user": os.getenv("DB_USER", "postgres"),
    "password": os.getenv("DB_PASSWORD", "123456")
}

# Đường dẫn thư mục lưu trữ Vector của ChromaDB trên ổ cứng
CHROMA_PATH = os.getenv("CHROMA_PATH", "./chroma_data")

# Mô hình Embedding đa ngôn ngữ (nhẹ, hỗ trợ tiếng Việt tốt, vector 384 chiều)
# Có thể đổi thành 'BAAI/bge-m3' nếu muốn độ chính xác cao hơn (vector 1024 chiều)
EMBEDDING_MODEL_NAME = os.getenv(
    "EMBEDDING_MODEL_NAME",
    "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
)

# Bảng trọng số chuẩn hóa của 3 hành vi cốt lõi trong hệ thống
ACTION_WEIGHTS = {
    "VIEW": 0.1,          # Xem chi tiết sự kiện (sẽ được cộng thêm điểm thưởng từ dwell_seconds tối đa +0.3)
    "CLICK": 0.25,        # Bấm vào xem sự kiện từ card gợi ý hoặc danh sách
    "SEARCH_CLICK": 0.3,  # Tìm kiếm chủ động theo từ khóa/thể loại rồi bấm vào xem (ý định cao)
    "BOOK": 1.0           # Đặt vé thành công (status = 'PAID' trong bảng bookings)
}

# Tham số suy biến (Decay Parameters)
TIME_DECAY_LAMBDA = 0.05   # Hệ số suy giảm theo số ngày trôi qua: exp(-0.05 * days)
ENDED_EVENT_PENALTY = 0.7  # Hệ số giảm ảnh hưởng nếu sự kiện trong lịch sử đã kết thúc
MAX_DWELL_BONUS = 0.3      # Điểm thưởng tối đa khi xem trang chi tiết lâu (>= 60 giây)
