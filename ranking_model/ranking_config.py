# Mọi con số và đường dẫn của phần model xếp hạng (ranking_model) để ở đây.

# thư viện chuẩn Python: os - đường dẫn, biến môi trường
import os

RANKING_FOLDER = os.path.dirname(os.path.abspath(__file__))
PROJECT_FOLDER = os.path.dirname(RANKING_FOLDER)

# ====== THƯ MỤC DỮ LIỆU (để NGOÀI repo, không đẩy lên GitHub) ======
# Mặc định: ai_official/meetup_data (cùng cấp với thư mục eventhub-ai)
MEETUP_DATA_FOLDER = os.getenv(
    "MEETUP_DATA_FOLDER", os.path.join(os.path.dirname(PROJECT_FOLDER), "meetup_data")
)
RAW_FOLDER = os.path.join(MEETUP_DATA_FOLDER, "raw")  # file gốc tải từ Kaggle
# đã đổi sang dạng bảng của EventHub
EVENTHUB_FORMAT_FOLDER = os.path.join(MEETUP_DATA_FOLDER, "eventhub_format")
FEATURE_FOLDER = os.path.join(MEETUP_DATA_FOLDER, "features")  # bảng đặc trưng để train

# ====== CHUYỂN DỮ LIỆU ======
SOURCE_TIMEZONE = "UTC"  # giờ trong meta-events.csv là giờ UTC
# Nashville dùng giờ miền Trung nước Mỹ (để biết sự kiện rơi vào cuối tuần không)
LOCAL_TIMEZONE = "America/Chicago"

# ====== TẠO BẢNG ĐẶC TRƯNG ======
SNAPSHOT_EVERY_DAYS = 7  # cứ 7 ngày lấy 1 "thời điểm gợi ý" (giống lúc user mở trang chủ)
WARMUP_DAYS = 56  # bỏ 8 tuần đầu: chưa ai có lịch sử nên chưa gợi ý được
# ứng viên = các sự kiện diễn ra trong 14 ngày tới tính từ thời điểm gợi ý
CANDIDATE_HORIZON_DAYS = 14
# mỗi (user, thời điểm) lấy ngẫu nhiên 20 sự kiện user KHÔNG đăng ký làm mẫu âm
NEGATIVES_PER_GROUP = 20
# user đăng ký quá nhiều sự kiện trong 14 ngày thì chỉ lấy 10 (tránh 1 người lấn át)
MAX_POSITIVES_PER_GROUP = 10
FAVORITE_EVENT_COUNT = 3  # giống EventHub: so với 3 sự kiện gần nhất user đã đăng ký
RANDOM_SEED = 42  # cố định để chạy lại ra đúng kết quả cũ
