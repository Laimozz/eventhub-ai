# Controller của gợi ý, tìm kiếm, nhận log hành vi user.
# Chỉ kiểm tra đầu vào rồi gọi services. Khuôn dữ liệu vào/ra ở schemas/recommend_schema.py.

# thư viện: fastapi - gom nhiều API vào 1 nhóm (APIRouter), báo lỗi HTTP (HTTPException)
from fastapi import APIRouter, HTTPException

# thư viện chuẩn Python: queue - dùng để bắt lỗi hàng đợi đầy (queue.Full)
import queue

# thư viện chuẩn Python: time - lấy thời gian nhận log
import time

# thư viện chuẩn Python: uuid - tạo mã phiên gợi ý không bị trùng
import uuid

# từ file: config.py - số gợi ý mặc định, danh sách hành động hợp lệ
from config import DEFAULT_TOP_K, ALLOWED_ACTION_LIST

# từ file: schemas/recommend_schema.py - khuôn dữ liệu vào/ra
from schemas.recommend_schema import (
    LogInput,
    LogResponse,
    QueueSizeResponse,
    RecommendResponse,
    SearchResponse,
    VectorStatusResponse,
)

# từ file: workers/log_queue.py - log_queue (hàng đợi RAM)
from workers.log_queue import log_queue

# từ file: services/recommend_service.py - 3 phần gợi ý, sự kiện giống 1 sự kiện, tìm kiếm bằng chữ
from services.recommend_service import (
    get_interested_events,
    get_related_events,
    get_hot_events,
    get_similar_events,
    get_events_by_text,
)

# từ file: services/vector_sync_service.py - xem tình trạng vector
from services.vector_sync_service import get_vector_status

# hàm thư viện fastapi: tạo nhóm API, main.py gắn nhóm này vào app
router = APIRouter()


def add_log_to_queue(log_data):
    # Bỏ log vào hàng đợi RAM.
    # Trả về True nếu bỏ vào được, False nếu hàng đợi đầy
    try:
        # hàm thư viện queue: bỏ log vào hàng đợi, đầy thì báo lỗi ngay, không chờ
        log_queue.put_nowait(log_data)
    except queue.Full:
        return False
    return True


def create_session(user_id, event_list):
    # Tạo phiên gợi ý: ghi lại những sự kiện vừa cho user xem
    # (log SHOW, đi qua hàng đợi, không ghi DB).
    # Sau SESSION_CLOSE_MINUTES phút, sự kiện nào trong phiên không được bấm sẽ bị trừ điểm
    if user_id <= 0:
        return ""
    if len(event_list) == 0:
        return ""

    shown_event_id_list = []
    for event_data in event_list:
        shown_event_id_list.append(event_data["id"])

    # hàm thư viện uuid: tạo mã ngẫu nhiên không trùng, lấy dạng chuỗi 32 ký tự
    session_id = uuid.uuid4().hex
    log_data = {
        "user_id": user_id,
        "action": "SHOW",
        "session_id": session_id,
        "shown_event_ids": shown_event_id_list,
        "time": time.time(),
    }

    # Hàng đợi đầy thì vẫn trả gợi ý cho user, chỉ là phiên này không được tính
    if add_log_to_queue(log_data) == False:
        return ""
    return session_id


def make_recommend_response(user_id, event_list):
    # Gói danh sách sự kiện gợi ý kèm mã phiên gợi ý
    session_id = create_session(user_id, event_list)
    return {"user_id": user_id, "session_id": session_id, "event_list": event_list}


@router.post("/log", response_model=LogResponse)
async def receive_log(log_input: LogInput):
    # Dùng async def (ngoại lệ của quy tắc "dùng def thường"):
    # hàm này KHÔNG chờ gì cả (chỉ bỏ log vào hàng đợi RAM bằng put_nowait),
    # nên chạy thẳng trên vòng lặp chính của server, không phải chuyển sang thread pool.
    # Đo trên máy 8 nhân: khoảng 1980 log/giây, so với khoảng 1300 log/giây khi dùng def thường.
    # Tuyệt đối không gọi DB hay đọc/ghi file trong hàm này, vì sẽ làm đứng cả server.

    # --- Bước 1: kiểm tra dữ liệu ---
    if log_input.user_id <= 0:
        # Khách chưa đăng nhập thì không tính điểm
        return {"status": "ignored"}
    if log_input.action not in ALLOWED_ACTION_LIST:
        raise HTTPException(status_code=400, detail="action không hợp lệ")

    view_seconds = log_input.view_seconds
    if view_seconds < 0:
        view_seconds = 0

    # --- Bước 2: đổi thành dict gọn, thêm thời gian nhận ---
    log_data = {
        "user_id": log_input.user_id,
        "action": log_input.action,
        "event_id": log_input.event_id,
        "view_seconds": view_seconds,
        "session_id": log_input.session_id,
        "time": time.time(),
    }

    # --- Bước 3: bỏ vào hàng đợi RAM ---
    # Không ghi file hay DB ở đây nên trả lời rất nhanh
    if add_log_to_queue(log_data) == False:
        raise HTTPException(status_code=503, detail="Hàng đợi đầy, thử lại sau")
    return {"status": "queued"}


@router.get("/queue-size", response_model=QueueSizeResponse)
def get_queue_size():
    # Xem hiện có bao nhiêu log đang chờ trong RAM
    return {"size": log_queue.qsize()}


# response_model_exclude_none=True: trường điểm nào API không dùng (None) thì không trả về


@router.get(
    "/recommend/interest/{user_id}",
    response_model=RecommendResponse,
    response_model_exclude_none=True,
)
def suggest_interested_events(user_id: int, top_k: int = DEFAULT_TOP_K):
    # Phần 1: sự kiện user đang quan tâm (chưa kết thúc)
    if user_id <= 0:
        return {"user_id": user_id, "session_id": "", "event_list": []}
    event_list = get_interested_events(user_id, top_k, time.time())
    return make_recommend_response(user_id, event_list)


@router.get(
    "/recommend/related/{user_id}",
    response_model=RecommendResponse,
    response_model_exclude_none=True,
)
def suggest_related_events(user_id: int, top_k: int = DEFAULT_TOP_K):
    # Phần 2: sự kiện liên quan tới sự kiện user đang quan tâm (chưa kết thúc)
    if user_id <= 0:
        return {"user_id": user_id, "session_id": "", "event_list": []}
    event_list = get_related_events(user_id, top_k, time.time())
    return make_recommend_response(user_id, event_list)


@router.get("/recommend/hot", response_model=RecommendResponse, response_model_exclude_none=True)
def suggest_hot_events(user_id: int = 0, top_k: int = DEFAULT_TOP_K):
    # Phần 3: sự kiện đang hot (vé đã bán / số ngày mở bán).
    # Khách chưa đăng nhập cũng xem được
    event_list = get_hot_events(user_id, top_k, time.time())
    return make_recommend_response(user_id, event_list)


@router.get(
    "/recommend/similar/{event_id}",
    response_model=RecommendResponse,
    response_model_exclude_none=True,
)
def suggest_similar_events(event_id: int, user_id: int = 0, top_k: int = DEFAULT_TOP_K):
    # Sự kiện giống 1 sự kiện (mục "Có thể bạn cũng thích" ở trang chi tiết sự kiện).
    # Chỉ dựa vào vector
    event_list = get_similar_events(event_id, top_k)
    return make_recommend_response(user_id, event_list)


@router.get("/search", response_model=SearchResponse, response_model_exclude_none=True)
def search(q: str, top_k: int = 10):
    # Tìm sự kiện CHƯA KẾT THÚC bằng chữ: lai vector + từ khóa, gộp bằng RRF
    query_text = q.strip()
    if query_text == "":
        return {"query": q, "event_list": []}
    event_list = get_events_by_text(query_text, top_k)
    return {"query": q, "event_list": event_list}


@router.get("/vector-status", response_model=VectorStatusResponse)
def vector_status():
    # Đã có bao nhiêu sự kiện có vector,
    # còn bao nhiêu thư chưa đọc (sự kiện đang chờ tạo lại vector)
    return get_vector_status()
