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
QUEUE_MAX_SIZE = 10000  # đầy thì API trả lỗi 503, tránh tràn RAM
BATCH_SIZE = 100  # đủ 100 log thì ghi file
FLUSH_SECONDS = 2  # hoặc sau 2 giây (nếu có log chờ) thì ghi file

# ====== WORKER ======
WORKER_SLEEP_SECONDS = 1  # thread nghỉ bao lâu khi không có file để xử lý
# Worker tính điểm trên RAM, cứ SCORE_SAVE_SECONDS giây mới ghi điểm vào DB 1 lần
# (gom mọi user vừa đổi điểm vào 1 giao dịch).
# Số càng lớn thì càng ít ghi DB (nhẹ máy) nhưng API gợi ý thấy điểm mới chậm hơn bấy nhiêu giây.
SCORE_SAVE_SECONDS = 3
SCORE_INSERT_PAGE_SIZE = 1000  # 1 câu INSERT điểm chứa tối đa 1000 dòng
# Mỗi thread worker giữ điểm của các user đã đọc trên RAM (không phải đọc lại DB mỗi lần).
# Quá bấy nhiêu user thì xóa bớt RAM, lần sau đọc lại từ DB.
USER_CACHE_MAX_SIZE = 20000

# ====== IN LOG RA MÀN HÌNH WORKER (để trình bày, giải thích cách tính điểm) ======
# Mỗi log mới được in: user nào, làm gì, điểm sự kiện trước -> sau, phiên nào bị đóng, card nào bị trừ.
# Tắt khi đo tải (LOG_PRINT_ENABLED=0): in hàng nghìn dòng mỗi giây làm worker chậm hẳn
LOG_PRINT_ENABLED = os.getenv("LOG_PRINT_ENABLED", "1") == "1"
# 1 file lô in tối đa bấy nhiêu log, phần còn lại vẫn tính điểm bình thường nhưng không in
LOG_PRINT_MAX_PER_BATCH = 30
# Cuối mỗi user in bấy nhiêu sự kiện có điểm cao nhất
LOG_PRINT_TOP_EVENTS = 5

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

# Chỉ gợi ý sự kiện có trạng thái này (và giờ kết thúc phải sau bây giờ)
ACTIVE_EVENT_STATUS_LIST = ["APPROVED", "ONGOING"]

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

# Sự kiện đã mua thì không gợi ý lại ở phần "đang quan tâm" và "đang hot" (user đã có vé rồi),
# nhưng vẫn dùng làm sự kiện gốc để tìm sự kiện liên quan. Muốn vẫn hiện thì đổi thành False
HIDE_BOUGHT_EVENTS = True

# Điểm giảm dần theo ngày: cứ DAYS_TO_HALF_SCORE ngày thì điểm còn một nửa
DAYS_TO_HALF_SCORE = 7

# Phiên gợi ý: sau SESSION_CLOSE_MINUTES phút thì đóng phiên.
# Sự kiện nào được gợi ý mà user không bấm vào thì bị
# trừ SKIP_MINUS_SCORE / log2(vị trí card + 1) điểm
# (card 1 bị trừ 0.3, card 6 chỉ bị trừ khoảng 0.11, vì card càng ở dưới user càng dễ chưa nhìn tới)
SESSION_CLOSE_MINUTES = 30
SKIP_MINUS_SCORE = 0.3

# Điểm (sau khi đã giảm theo ngày) gần bằng 0 hơn mức này thì xóa khỏi file cho gọn
SCORE_REMOVE_BELOW = 0.05

# ====== GỢI Ý ======
DEFAULT_TOP_K = 6  # mỗi API trả về bao nhiêu sự kiện nếu không truyền top_k
MIN_INTEREST_SCORE = 0.5  # điểm từ mức này trở lên mới coi là "đang quan tâm"
# lấy 3 sự kiện user thích nhất (mới mua hoặc điểm cao) làm gốc để tìm sự kiện liên quan
FAVORITE_EVENT_COUNT = 3
# lấy 100 sự kiện giống nhất theo vector, rồi mới hỏi DB xem cái nào chưa kết thúc
RELATED_CANDIDATE_COUNT = 100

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

# Đổi chữ thành vector thì nhớ bấy nhiêu đoạn chữ gần đây
# (câu tìm kiếm hay gặp không phải chạy model lại)
TEXT_VECTOR_CACHE_SIZE = 1024
# Bật/tắt phần vector (1 = bật). Bài test hiệu năng ghi log tắt đi để chỉ đo phần nhận log
EMBEDDING_ENABLED = os.getenv("EMBEDDING_ENABLED", "1") == "1"

VECTOR_FOLDER = os.path.join(BASE_FOLDER, "vectors")
VECTOR_FILE = os.path.join(VECTOR_FOLDER, "event_vectors.npz")

# Cứ bấy nhiêu giây đọc "hộp thư" event_ai_sync_logs 1 lần
# (admin/nhà tổ chức thêm hoặc sửa sự kiện thì có thư mới)
EVENT_SYNC_SECONDS = 5
# mỗi lần đọc tối đa bấy nhiêu thư chưa đọc (sự kiện cần tạo lại vector)
EVENT_SYNC_MAX_PER_ROUND = 200

# ====== TÌM KIẾM BẰNG CHỮ (/search) ======
# Lai 2 cách rồi gộp bằng RRF (Reciprocal Rank Fusion),
# giống hybrid search của Elasticsearch, Azure AI Search:
#   điểm RRF = tổng của 1 / (SEARCH_RRF_K + thứ hạng trong từng danh sách)
SEARCH_CANDIDATE_COUNT = 50  # mỗi cách (vector, từ khóa) lấy bấy nhiêu kết quả trước khi gộp
# hằng số k của RRF, 60 là giá trị mặc định trong bài báo gốc và trong Elasticsearch
SEARCH_RRF_K = 60
# Trọng số của từng bảng khi gộp (RRF có trọng số, Elasticsearch và Azure AI Search đều hỗ trợ).
# Vector là chính, từ khóa là phụ: full-text của PostgreSQL tách tiếng Việt theo âm tiết
# ("ứng dụng" -> "ứng", "dụng"), nên hay khớp nhầm.
# Đo trên e2e_test/embedding_models/ (e5-small):
# chỉ vector MRR 0.976, RRF 1:1 còn 0.945, RRF 3:1 là 0.964.
# Từ khóa vẫn giúp bắt đúng tên riêng và tìm ra ngay sự kiện vừa tạo khi vector chưa kịp mã hóa.
SEARCH_VECTOR_WEIGHT = 3.0
SEARCH_KEYWORD_WEIGHT = 1.0

# Sự kiện hot = số vé đã bán / số ngày đã mở bán
# (ít nhất HOT_MIN_DAYS ngày, tránh chia cho số quá nhỏ)
HOT_MIN_DAYS = 1.0

# Hành động user được phép gửi lên API /log
#   VIEW     : xem trang chi tiết sự kiện (frontend gửi khi rời trang, kèm số giây xem)
#   CHECKOUT : bắt đầu đặt vé (backend gửi khi tạo booking PENDING)
#   BUY      : mua vé thành công (backend gửi 1 lần khi booking chuyển sang PAID)
ALLOWED_ACTION_LIST = ["VIEW", "CHECKOUT", "BUY"]
# Ai được gửi hành động nào:
#   VIEW              : frontend gửi thẳng lên POST /log, user lấy từ JWT
#   CHECKOUT, BUY     : chỉ backend gửi lên POST /internal/log (kèm X-Internal-Key),
#                       để không ai giả "đã mua vé"
BACKEND_ACTION_LIST = ["CHECKOUT", "BUY"]

# ====== XÁC THỰC (JWT do backend Spring cấp, xem JwtService.java) ======
# Khóa bí mật dùng chung với backend (biến JWT_SECRET của backend, dạng Base64).
# AI service chỉ dùng để KIỂM TRA chữ ký, không tạo token
JWT_SECRET = os.getenv("JWT_SECRET", "")
JWT_ISSUER = "eventhub"  # giống ISSUER trong JwtService.java
JWT_AUDIENCE = "eventhub-api"  # giống AUDIENCE trong JwtService.java
# Backend đặt access token trong cookie httpOnly tên này (AuthCookies.java, path "/api").
# Trình duyệt chỉ gửi cookie khi gọi đường dẫn bắt đầu bằng /api,
# nên frontend phải proxy AI service vào /api/ai-service/... (xem README)
ACCESS_TOKEN_COOKIE_NAME = "access_token"
# Nhớ kết quả kiểm tra của bấy nhiêu token gần nhất (mỗi token chỉ tính chữ ký 1 lần)
JWT_CACHE_SIZE = 10000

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
LLM_SQL_TIMEOUT_MS = 3000  # câu SQL chạy quá 3 giây thì DB tự hủy
LLM_SQL_MAX_ROWS = 200  # chỉ lấy tối đa 200 dòng kết quả

# Các API chỉ backend Spring được gọi (chat, /internal/log, xem tình trạng hệ thống):
# backend gửi kèm key này (header X-Internal-Key), giữ cùng giá trị ở 2 bên
INTERNAL_API_KEY = os.getenv("INTERNAL_API_KEY", "")

# Model LLM (Gemini). API key đặt ở GEMINI_API_KEY trong .env, thư viện google-genai tự đọc
# gemini-2.5-* không còn mở cho tài khoản mới (lỗi 404).
# Thử ngày 29/11/2026: gemini-3.8-flash quá tải
# (1 câu chào mất hơn 60 giây rồi lỗi 504), gemini-3.5-flash trả lời bình thường
LLM_DEFAULT_MODEL = os.getenv("LLM_MODEL", "gemini-3.5-flash")
ALLOWED_LLM_MODEL_LIST = ["gemini-3.5-flash", "gemini-3.5-flash-lite", "gemini-3.8-flash"]
# Gemini quá 60 giây chưa trả lời thì bỏ, báo "hệ thống AI đang bận" (không để API treo)
LLM_TIMEOUT_SECONDS = 60
# Mức "suy nghĩ" trước khi trả lời:
#   minimal (nhanh nhất, ít token) / low / medium / high (chậm, tốn token).
# Đo câu chào ngắn: minimal 0.9 giây, low 15 giây và tốn thêm khoảng 600 token suy nghĩ
LLM_THINKING_LEVEL = os.getenv("LLM_THINKING_LEVEL", "low")
LLM_MAX_TOKENS = 2000  # số token tối đa của 1 câu trả lời
LLM_HISTORY_COUNT = 6  # gửi kèm 6 tin nhắn gần nhất để LLM hiểu ngữ cảnh

FREE_MONTHLY_TOKENS = 200000  # nhà tổ chức chưa mua gói thì mỗi tháng được 200 nghìn token
CHAT_PAGE_SIZE = 20  # mỗi lần cuộn lên lấy 20 tin nhắn
CHAT_TITLE_LENGTH = 50  # tên cuộc trò chuyện = 50 ký tự đầu của câu hỏi đầu tiên
CHAT_MAX_QUESTION_LENGTH = 500
CHAT_PROMPT_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "ai", "chat_prompt.md")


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
