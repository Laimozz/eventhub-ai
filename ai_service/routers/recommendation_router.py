# Controller của gợi ý, tìm kiếm, nhận log hành vi user.
# Chỉ kiểm tra quyền và đầu vào rồi gọi services.
# Khuôn dữ liệu vào/ra (DTO) ở dto/recommendation_dto.py, kiểm tra quyền ở routers/dependencies.py.
#
# Quyền của từng API:
#   POST /log                  : user đã đăng nhập (JWT), chỉ gửi VIEW, user lấy từ JWT
#   POST /internal/log         : chỉ backend (X-Internal-Key), gửi CHECKOUT / BUY
#   GET  /recommend/feed       : ai cũng xem được (mục "Gợi ý cho bạn", 12 sự kiện / trang;
#                                khách chưa đăng nhập chỉ có sự kiện hot / sắp diễn ra)
#   GET  /recommend/similar/.. : ai cũng xem được
#   GET  /search               : ai cũng xem được (có JWT thì tạo phiên tìm kiếm để cộng điểm)
#   GET  /queue-size, /vector-status : chỉ backend (xem tình trạng hệ thống)

# thư viện: fastapi - gom nhiều API vào 1 nhóm (APIRouter), báo lỗi HTTP (HTTPException),
# chạy hàm kiểm tra quyền trước mỗi API (Depends)
from fastapi import APIRouter, HTTPException, Depends

# thư viện chuẩn Python: time - lấy thời gian nhận log
import time

# từ file: routers/dependencies.py - kiểm tra quyền
from routers.dependencies import get_current_user, get_optional_user, check_internal_key

# từ file: dto/recommendation_dto.py - khuôn dữ liệu vào/ra của API
from dto.recommendation_dto import (
    ViewLogInput,
    BackendLogInput,
    LogResponse,
    QueueSizeResponse,
    RecommendResponse,
    FeedResponse,
    SearchResponse,
    VectorStatusResponse,
)

# từ file: dto/interaction_log_dto.py - cấu trúc 1 log hành động trong hàng đợi
from dto.interaction_log_dto import ActionLog

# từ file: workers/interaction_log_queue.py - hàng đợi log trên RAM
from workers.interaction_log_queue import log_queue, add_log_to_queue

# từ file: services/recommendation_service.py - mỗi UC 1 hàm lớn, trả về đúng DTO của API
from services.recommendation_service import (
    get_feed_page,
    search_events,
    get_similar_events,
)

# từ file: services/vector_sync_service.py - xem tình trạng vector
from services.vector_sync_service import get_vector_status

# ====== Hằng số chỉ dùng trong file này ======
DEFAULT_TOP_K = 6  # mỗi API trả về bao nhiêu sự kiện nếu không truyền top_k
# Hành động user được phép gửi lên API /log
#   VIEW     : xem trang chi tiết sự kiện (frontend gửi khi rời trang, kèm số giây xem)
#   CHECKOUT : bắt đầu đặt vé (backend gửi khi tạo booking PENDING)
#   BUY      : mua vé thành công (backend gửi 1 lần khi booking chuyển sang PAID)
# Ai được gửi hành động nào:
#   VIEW              : frontend gửi thẳng lên POST /log, user lấy từ JWT
#   CHECKOUT, BUY     : chỉ backend gửi lên POST /internal/log (kèm X-Internal-Key),
#                       để không ai giả "đã mua vé"
BACKEND_ACTION_LIST = ["CHECKOUT", "BUY"]

# hàm thư viện fastapi: tạo nhóm API, main.py gắn nhóm này vào app
router = APIRouter()


# Không khai báo response_model ở /log (khuôn trả về vẫn là LogResponse):
# kiểm tra khuôn trả về tốn thêm khoảng 25 micro giây mỗi request, /log là API được gọi nhiều nhất
@router.post("/log", response_model=LogResponse)
async def receive_view_log(
    log_input: ViewLogInput, user_id: int = Depends(get_current_user)
) -> LogResponse:
    # User xem trang chi tiết sự kiện (frontend gửi khi user rời trang).
    # user_id lấy từ JWT (Depends), không lấy từ body: không ai gửi log thay người khác được.
    #
    # Dùng async def (ngoại lệ của quy tắc "dùng def thường"):
    # hàm này KHÔNG chờ gì cả (chỉ bỏ log vào hàng đợi RAM bằng put_nowait),
    # nên chạy thẳng trên vòng lặp chính của server, không phải chuyển sang thread pool.
    # Đo trên máy 8 nhân: khoảng 1980 log/giây, so với khoảng 1300 log/giây khi dùng def thường.
    # Tuyệt đối không gọi DB hay đọc/ghi file trong hàm này, vì sẽ làm đứng cả server.
    # --- Bước 1: đóng gói 1 log VIEW, kèm thời gian nhận (số giây xem âm thì coi là 0) ---
    log_data: ActionLog = ActionLog(
        user_id=user_id,
        action="VIEW",
        event_id=log_input.event_id,
        view_seconds=max(0, log_input.view_seconds),
        session_id=log_input.session_id,
        time=time.time(),
    )
    # --- Bước 2: bỏ vào hàng đợi RAM (thread ghi file và worker xử lý sau) ---
    if add_log_to_queue(log_data) == False:
        raise HTTPException(
            status_code=503,
            detail="Hàng đợi đầy, thử lại sau",
        )
    return LogResponse(status="queued")


@router.post(
    "/internal/log", response_model=LogResponse, dependencies=[Depends(check_internal_key)]
)
async def receive_backend_log(log_input: BackendLogInput) -> LogResponse:
    # Backend báo user đặt vé (CHECKOUT) hoặc mua vé thành công (BUY).
    # Chỉ backend gọi được (X-Internal-Key), nên không ai tự gửi "đã mua vé" để gian lận điểm
    if log_input.user_id <= 0:
        raise HTTPException(
            status_code=400,
            detail="user_id không hợp lệ",
        )
    if log_input.action not in BACKEND_ACTION_LIST:
        raise HTTPException(
            status_code=400,
            detail="action phải là CHECKOUT hoặc BUY",
        )
    log_data: ActionLog = ActionLog(
        user_id=log_input.user_id,
        action=log_input.action,
        event_id=log_input.event_id,
        view_seconds=0,
        session_id=log_input.session_id,
        time=time.time(),
    )
    if add_log_to_queue(log_data) == False:
        raise HTTPException(
            status_code=503,
            detail="Hàng đợi đầy, thử lại sau",
        )
    return LogResponse(status="queued")


@router.get(
    "/queue-size", response_model=QueueSizeResponse, dependencies=[Depends(check_internal_key)]
)
def get_queue_size() -> QueueSizeResponse:
    # Xem hiện có bao nhiêu log đang chờ trong RAM
    return QueueSizeResponse(size=log_queue.qsize())


# response_model_exclude_none=True: trường điểm nào API không dùng (None) thì không trả về


@router.get("/recommend/feed", response_model=FeedResponse, response_model_exclude_none=True)
def suggest_feed(
    part_of_sections: int = 0, session_id: str = "", user_id: int = Depends(get_optional_user)
) -> FeedResponse:
    # Mục "Gợi ý cho bạn", 12 sự kiện mỗi part:
    #   part_of_sections = 0: mở phiên mới (6 sự kiện thích nhất + 6 sự kiện giống)
    #   bấm "Xem thêm": gọi lại với part_of_sections + 1 và session_id vừa nhận
    # Mỗi part ghi 1 log SHOW vào cùng phiên (kind FEED). Số part dùng để trừ điểm lấy từ
    # log SHOW do server ghi, không tin số client gửi
    return get_feed_page(user_id, session_id, part_of_sections)


@router.get(
    "/recommend/similar/{event_id}",
    response_model=RecommendResponse,
    response_model_exclude_none=True,
)
def suggest_similar_events(
    event_id: int, top_k: int = DEFAULT_TOP_K, user_id: int = Depends(get_optional_user)
) -> RecommendResponse:
    # Sự kiện giống 1 sự kiện (mục "Có thể bạn cũng thích" ở trang chi tiết sự kiện).
    # Chỉ dựa vào vector
    return get_similar_events(user_id, event_id, top_k)


@router.get("/search", response_model=SearchResponse, response_model_exclude_none=True)
def search(q: str, top_k: int = 10, user_id: int = Depends(get_optional_user)) -> SearchResponse:
    # Tìm sự kiện CHƯA KẾT THÚC bằng mô tả (vector Gemini).
    # User đã đăng nhập: mở phiên tìm kiếm, bấm vào kết quả sẽ được cộng điểm thưởng
    query_text: str = q.strip()
    if query_text == "":
        return SearchResponse(
            query=query_text,
            session_id="",
            event_list=[],
        )
    return search_events(user_id, query_text, top_k)


@router.get(
    "/vector-status",
    response_model=VectorStatusResponse,
    dependencies=[Depends(check_internal_key)],
)
def vector_status() -> VectorStatusResponse:
    # Đã có bao nhiêu sự kiện có vector,
    # còn bao nhiêu thư chưa đọc (sự kiện đang chờ tạo lại vector)
    return get_vector_status()
