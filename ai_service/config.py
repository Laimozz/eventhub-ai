# thư viện chuẩn Python: os - làm việc với thư mục, file và biến môi trường
import os

# thư viện: python-dotenv - đọc file .env (API key, mật khẩu) thành biến môi trường
from dotenv import load_dotenv

# hàm thư viện python-dotenv: nạp file .env nằm cạnh file này.
# Biến đã đặt sẵn trong môi trường thì giữ nguyên
load_dotenv(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env"))

# ====== SỐ THREAD (SỬA Ở ĐÂY) ======
# Số phần chia log = số thread xử lý log. Muốn 6 thread thì đổi 4 thành 6.
# Lưu ý: chỉ đổi khi thư mục pending đã trống (worker xử lý hết file cũ)
NUMBER_OF_PART = 4

# ====== THƯ MỤC ======
BASE_FOLDER = os.getenv("LOG_DATA_FOLDER", "log_data")
PENDING_FOLDER = os.path.join(BASE_FOLDER, "pending")  # file lô đang chờ xử lý
# file lô đã xử lý xong (giữ lại để xem lại log gốc)
DONE_FOLDER = os.path.join(BASE_FOLDER, "done")

# ====== HÀNG ĐỢI RAM ======
BATCH_SIZE = 100  # đủ 100 log thì ghi file

# ====== WORKER ======
# Worker tính điểm trên RAM, cứ SCORE_SAVE_SECONDS giây mới ghi điểm vào DB 1 lần
# (gom mọi user vừa đổi điểm vào 1 giao dịch).
# Số càng lớn thì càng ít ghi DB (nhẹ máy) nhưng API gợi ý thấy điểm mới chậm hơn bấy nhiêu giây.
SCORE_SAVE_SECONDS = 3

# ====== IN LOG RA MÀN HÌNH WORKER (để trình bày, giải thích cách tính điểm) ======
# Mỗi log mới được in: user nào, làm gì, điểm sự kiện trước -> sau, phiên nào bị đóng, card nào bị trừ.
# Tắt khi đo tải (LOG_PRINT_ENABLED=0): in hàng nghìn dòng mỗi giây làm worker chậm hẳn
LOG_PRINT_ENABLED = os.getenv("LOG_PRINT_ENABLED", "1") == "1"

# ====== DATABASE ======
# Đọc sự kiện và vé. Ghi điểm yêu thích đã tổng hợp (bảng user_event_scores, user_score_states).
# Log thô của user KHÔNG ghi vào DB, chỉ nằm trong file lô.
DB_CONFIG = {
    "host": os.getenv("DB_HOST", "localhost"),
    "port": int(os.getenv("DB_PORT", "5433")),
    "database": os.getenv("DB_NAME", "eventhub_db"),
    "user": os.getenv("DB_USER", "postgres"),
    "password": os.getenv("DB_PASSWORD", "123456"),
}


# ====== CÁCH TÍNH ĐIỂM (giải thích: docs/CONG_THUC_DIEM_YEU_THICH.md) ======
# Điểm 1 lần xem =
#   VIEW_SCORE + VIEW_TIME_SCORE_MAX * min(số giây xem, VIEW_TIME_MAX_SECONDS)
#   / VIEW_TIME_MAX_SECONDS
VIEW_SCORE = 1.0  # mở trang chi tiết sự kiện là được 1 điểm
VIEW_TIME_SCORE_MAX = 2.0  # xem lâu được cộng thêm, nhiều nhất 2 điểm
VIEW_TIME_MAX_SECONDS = 120  # xem từ 120 giây trở lên là được cộng đủ 2 điểm
MISCLICK_SECONDS = 3  # xem dưới 3 giây coi như bấm nhầm
MISCLICK_SCORE = 0.2  # bấm nhầm chỉ được 0.2 điểm

# Chống F5: xem lại cùng 1 sự kiện trong VIEW_REPEAT_MINUTES
# phút thì chỉ tính lần xem có điểm cao nhất
# (mượn khái niệm "phiên 30 phút" của các công cụ phân tích web như Google Analytics)
VIEW_REPEAT_MINUTES = 30

# Đặt vé và mua vé là quan tâm rất rõ ràng nên điểm cao hơn nhiều so với 1 lần xem (tối đa 3 điểm)
CHECKOUT_SCORE = 4.0  # bắt đầu đặt vé (backend tạo booking PENDING), chưa chắc đã trả tiền
BUY_SCORE = 10.0  # thanh toán thành công (booking PAID)

# Sự kiện đã mua trong BUY_MEMORY_DAYS ngày gần đây luôn được dùng làm gốc cho phần "liên quan",
# dù điểm đã giảm thấp (user mua vé rất ít, 1-3 lần mỗi năm, không nên quên gu của họ sau vài tuần).
# Algolia cũng tính hồ sơ sở thích của user từ hành vi trong 90 ngày gần nhất.
BUY_MEMORY_DAYS = 90


# Điểm giảm dần theo ngày: cứ DAYS_TO_HALF_SCORE ngày thì điểm còn một nửa
DAYS_TO_HALF_SCORE = 7

# Phiên gợi ý: đóng sau SESSION_CLOSE_MINUTES phút tính từ lần tải part cuối. Phiên của mục
# "Gợi ý cho bạn" đóng sớm hơn khi user mở lại mục đó (F5, bấm sự kiện rồi quay lại trang chủ),
# xem FEED_CLOSE_GRACE_SECONDS. 1 phiên gồm nhiều part 12 sự kiện (bấm "Xem thêm" = part tiếp).
#   - Không bấm card nào: không đổi điểm (chỉ lướt qua, không phải chê).
#   - Có bấm: gọi D = part sâu nhất có card được bấm (part đầu là 0).
#     Card bị lướt qua ở part k (k <= D) bị trừ SKIP_MINUS_SCORE * (D - k + 1):
#     user càng phải bấm "Xem thêm" nhiều lần mới thấy cái muốn xem thì card ở trên càng bị trừ nặng.
#     Card ở part sau D không bị trừ (user chỉ tải thêm rồi thôi).
#     Tổng phần bị trừ chia đều cộng cho các card được bấm: trừ bao nhiêu cộng bấy nhiêu.
# Ví dụ 12 card / part, bấm 1 card ở part 2 (D = 2): mỗi card part 0 bị -0.06, part 1 bị
# -0.04, 11 card còn lại của part 2 bị -0.02, card được bấm +1.42.
# Trước đây trừ 0.3 cả khi không bấm gì: test tải lại trang chủ 56 lần (04/12/2026) làm cả
# 28 sự kiện của 1 user bị điểm âm (thấp nhất -2.69), 3 mục gợi ý đều trống.
SESSION_CLOSE_MINUTES = 30
SKIP_MINUS_SCORE = 0.02

# Bấm vào sự kiện từ kết quả TÌM KIẾM (ô tìm kiếm / trang Khám phá) rồi xem từ MISCLICK_SECONDS
# giây trở lên: cộng thêm SEARCH_CLICK_SCORE (ngoài điểm xem). User tự gõ mô tả rồi chọn đúng
# sự kiện đó là tín hiệu rất mạnh, chỉ thua mua vé (CHECKOUT 4 < 6 < BUY 10).
# Mỗi sự kiện chỉ được cộng 1 lần trong VIEW_REPEAT_MINUTES phút (tìm lại rồi bấm lại không cộng thêm)
SEARCH_CLICK_SCORE = 6.0
# Chỉ ẩn sự kiện khỏi gợi ý khi điểm âm rõ (bị lướt qua ở card đầu khoảng 5 lần trong tuần
# trong khi user bấm card khác). Hơi âm thì chỉ xếp sau, không ẩn hẳn
HIDE_BELOW_SCORE = -0.5


# ====== GỢI Ý ======
MIN_INTEREST_SCORE = 0.5  # điểm từ mức này trở lên mới coi là "đang quan tâm"

# User mở lại trang gợi ý (F5, bấm sự kiện rồi quay lại): phiên gợi ý cũ được đóng sau
# FEED_CLOSE_GRACE_SECONDS giây (chờ log VIEW của sự kiện vừa xem tới kịp, vì frontend
# gửi log VIEW lúc rời trang chi tiết, gần như cùng lúc với trang chủ mở phiên mới)
FEED_CLOSE_GRACE_SECONDS = 60

# ====== EMBEDDING (vector sự kiện) ======
# Dùng 2 model, mỗi model cho 1 việc nó làm tốt nhất
# (đo trên e2e_test/embedding_models/, 42 câu tìm kiếm, 62 sự kiện seed):
#
#   Model                                   | Tìm kiếm MRR@10 | Liên quan: cùng thể loại | RAM
#   intfloat/multilingual-e5-small          | 0.976 (tốt nhất)| 72.6% (75.2% nếu trừ TB) | ~0.5GB
#   intfloat/multilingual-e5-base           | 0.931           | 71.9% (74.2% nếu trừ TB) | ~1GB
#   paraphrase-multilingual-MiniLM-L12-v2   | 0.862           | 81.0% (tốt nhất)         | ~0.5GB
#
# -> Tìm kiếm (so câu tìm kiếm với sự kiện) dùng e5-small,
# gợi ý liên quan (so sự kiện với sự kiện) dùng MiniLM.
# Cả 2 model nạp cùng lúc trong process API: cần khoảng 1.5GB RAM trống.
# Đặt 2 tên giống nhau thì chỉ nạp 1 model (tiết kiệm RAM, chất lượng gợi ý liên quan giảm).
# Thiếu RAM khi nạp model thì Windows báo lỗi "paging file is too small"
# hoặc chương trình tắt đột ngột.
# Đổi model thì vector cũ tự bị bỏ và tạo lại hết khi khởi động.
SEARCH_MODEL_NAME = os.getenv("SEARCH_MODEL_NAME", "intfloat/multilingual-e5-small")
RELATED_MODEL_NAME = os.getenv(
    "RELATED_MODEL_NAME", "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
)

# Bật/tắt phần vector (1 = bật). Bài test hiệu năng ghi log tắt đi để chỉ đo phần nhận log
EMBEDDING_ENABLED = os.getenv("EMBEDDING_ENABLED", "1") == "1"

VECTOR_FOLDER = os.path.join(BASE_FOLDER, "vectors")


# ====== TÌM KIẾM BẰNG CHỮ (/search) ======

# ====== TÌM KIẾM BẰNG GEMINI EMBEDDING (ô tìm kiếm /search) ======
# Bật thì /search xếp hạng bằng vector của Gemini (dùng GEMINI_API_KEY), lỗi mạng / hết
# quota thì tự quay về cách trên (e5 + MiniLM + từ khóa). Đặt SEARCH_USE_GEMINI=0 để tắt.
SEARCH_USE_GEMINI = os.getenv("SEARCH_USE_GEMINI", "1") == "1"


# ====== XÁC THỰC (JWT do backend Spring cấp, xem JwtService.java) ======
# Khóa bí mật dùng chung với backend (biến JWT_SECRET của backend, dạng Base64).
# AI service chỉ dùng để KIỂM TRA chữ ký, không tạo token
JWT_SECRET = os.getenv("JWT_SECRET", "")

# ====== CHATBOT AI CHO NHÀ TỔ CHỨC (câu hỏi -> LLM viết SQL -> chạy SQL) ======
# Tài khoản DB riêng để chạy câu SQL do AI viết: chỉ đọc,
# bị Row Level Security lọc theo nhà tổ chức (xem sql/chat_setup.sql).
# Tuyệt đối không chạy SQL của AI bằng DB_CONFIG (tài khoản postgres là superuser, bỏ qua RLS)
AI_READONLY_DB_CONFIG = {
    "host": DB_CONFIG["host"],
    "port": DB_CONFIG["port"],
    "database": DB_CONFIG["database"],
    "user": os.getenv("AI_READONLY_DB_USER", "ai_readonly"),
    "password": os.getenv("AI_READONLY_DB_PASSWORD", ""),
}

# Các API chỉ backend Spring được gọi (chat, /internal/log, xem tình trạng hệ thống):
# backend gửi kèm key này (header X-Internal-Key), giữ cùng giá trị ở 2 bên
INTERNAL_API_KEY = os.getenv("INTERNAL_API_KEY", "")

# Model LLM (Gemini). API key đặt ở GEMINI_API_KEY trong .env, thư viện google-genai tự đọc
# gemini-2.5-* không còn mở cho tài khoản mới (lỗi 404).
# Thử ngày 29/11/2026: gemini-3.8-flash quá tải
# (1 câu chào mất hơn 60 giây rồi lỗi 504), gemini-3.5-flash trả lời bình thường
# Ngày 05/12/2026 gemini-3.5-flash chậm (khoảng 40 giây / câu), gemini-3.5-flash-lite viết đúng SQL
# 4 câu hỏi mẫu trong 1.6 - 16 giây, kết quả giống flash -> dùng flash-lite làm mặc định
LLM_DEFAULT_MODEL = os.getenv("LLM_MODEL", "gemini-3.5-flash-lite")
# Mức "suy nghĩ" trước khi trả lời:
#   minimal (nhanh nhất, ít token) / low / medium / high (chậm, tốn token).
# Đo câu chào ngắn: minimal 0.9 giây, low 15 giây và tốn thêm khoảng 600 token suy nghĩ
LLM_THINKING_LEVEL = os.getenv("LLM_THINKING_LEVEL", "low")

CHAT_TITLE_LENGTH = 50  # tên cuộc trò chuyện = 50 ký tự đầu của câu hỏi đầu tiên
CHAT_MAX_QUESTION_LENGTH = 500

# ====== TRỢ LÝ HỎI ĐÁP (bong bóng chat góc phải: khách hàng, nhân viên, admin) ======
# Đo ngày 05/12/2026 cùng 1 câu hỏi (5.4 nghìn token dữ liệu, trả lời khoảng 800 token):
# gemini-3.5-flash 35 - 43 giây, gemini-3.5-flash-lite 11.6 giây, nội dung tương đương
ASSISTANT_MODEL = os.getenv("ASSISTANT_MODEL", "gemini-3.5-flash-lite")
# minimal: trả lời nhanh nhất (câu chào khoảng 1 giây), đủ cho hỏi đáp dựa trên dữ liệu gửi kèm
ASSISTANT_THINKING_LEVEL = os.getenv("ASSISTANT_THINKING_LEVEL", "minimal")


def make_folders():
    # Tạo thư mục part_0, part_1, ... cho cả pending và done, và thư mục vectors
    for part_number in range(NUMBER_OF_PART):
        pending_part_folder = os.path.join(PENDING_FOLDER, "part_" + str(part_number))
        done_part_folder = os.path.join(DONE_FOLDER, "part_" + str(part_number))

        # hàm thư viện os: tạo thư mục, đã có rồi thì bỏ qua
        os.makedirs(pending_part_folder, exist_ok=True)
        os.makedirs(done_part_folder, exist_ok=True)

    # hàm thư viện os: tạo thư mục vectors, đã có rồi thì bỏ qua
    os.makedirs(VECTOR_FOLDER, exist_ok=True)
