# Controller của gợi ý, tìm kiếm, nhận log hành vi user.
# Chỉ kiểm tra quyền và đầu vào rồi gọi services.
# Khuôn dữ liệu vào/ra ở schemas/recommend_schema.py, kiểm tra quyền ở routers/dependencies.py.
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

# thư viện chuẩn Python: queue - dùng để bắt lỗi hàng đợi đầy (queue.Full)
import queue

# thư viện chuẩn Python: time - lấy thời gian nhận log
import time

# thư viện chuẩn Python: uuid - tạo mã phiên gợi ý không bị trùng
import uuid


# từ file: routers/dependencies.py - kiểm tra quyền
from routers.dependencies import get_current_user, get_optional_user, check_internal_key

# từ file: schemas/recommend_schema.py - khuôn dữ liệu vào/ra
from schemas.recommend_schema import (
    ViewLogInput,
    BackendLogInput,
    LogResponse,
    QueueSizeResponse,
    RecommendResponse,
    FeedResponse,
    SearchResponse,
    VectorStatusResponse,
)

# từ file: schemas/log_schema.py - cấu trúc 1 log trong hàng đợi (hành động, phiên gợi ý)
from schemas.log_schema import ActionLog, ShowLog

# từ file: workers/log_queue.py - log_queue (hàng đợi RAM)
from workers.log_queue import log_queue

# từ file: services/recommend_service.py - 3 phần gợi ý, sự kiện giống 1 sự kiện, tìm kiếm bằng chữ
from services.recommend_service import (
    get_similar_events,
    get_events_by_text,
    get_feed_page,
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


def add_log_to_queue(log_data: ActionLog | ShowLog):
    # Bỏ log vào hàng đợi RAM.
    # Trả về True nếu bỏ vào được, False nếu hàng đợi đầy
    try:
        # hàm thư viện queue: bỏ log vào hàng đợi, đầy thì báo lỗi ngay, không chờ
        log_queue.put_nowait(log_data)
    except queue.Full:
        return False
    return True


def create_session(user_id, event_list, session_id="", page=0, kind="RECOMMEND"):
    # Ghi lại những sự kiện vừa cho user xem (log SHOW, đi qua hàng đợi, không ghi DB).
    #   - session_id rỗng: mở phiên mới. Có sẵn (bấm "Xem thêm"): thêm trang `page` vào phiên đó
    #   - kind: FEED (mục "Gợi ý cho bạn", nhiều part) / RECOMMEND (các mục gợi ý khác):
    #           đóng phiên thì trừ card bị lướt qua /
    #           SEARCH (tìm kiếm: bấm vào kết quả được cộng điểm thưởng)
    if user_id <= 0:
        return ""
    if len(event_list) == 0:
        return session_id

    shown_event_id_list = []
    for event_data in event_list:
        shown_event_id_list.append(event_data["id"])

    if session_id == "":
        # hàm thư viện uuid: tạo mã ngẫu nhiên không trùng, lấy dạng chuỗi 32 ký tự
        session_id = uuid.uuid4().hex
    log_data = ShowLog(
        user_id=user_id,
        action="SHOW",
        session_id=session_id,
        shown_event_ids=shown_event_id_list,
        page=page,
        kind=kind,
        time=time.time(),
    )

    # Hàng đợi đầy thì vẫn trả gợi ý cho user, chỉ là phiên này không được tính
    if add_log_to_queue(log_data) == False:
        return ""
    return session_id


def make_recommend_response(user_id, event_list):
    # Gói danh sách sự kiện gợi ý kèm mã phiên gợi ý
    session_id = create_session(user_id, event_list)
    return {"user_id": user_id, "session_id": session_id, "event_list": event_list}


def queue_one_log(user_id, action, event_id, view_seconds, session_id):
    # Tạo 1 log (cấu trúc ActionLog trong schemas/log_schema.py), thêm thời gian nhận,
    # bỏ vào hàng đợi RAM.
    # Không ghi file hay DB ở đây nên trả lời rất nhanh
    if view_seconds < 0:
        view_seconds = 0
    log_data = ActionLog(
        user_id=user_id,
        action=action,
        event_id=event_id,
        view_seconds=view_seconds,
        session_id=session_id,
        time=time.time(),
    )
    if add_log_to_queue(log_data) == False:
        raise HTTPException(status_code=503, detail="Hàng đợi đầy, thử lại sau")
    return {"status": "queued"}


# Không khai báo response_model ở /log (khuôn trả về vẫn là LogResponse):
# kiểm tra khuôn trả về tốn thêm khoảng 25 micro giây mỗi request, /log là API được gọi nhiều nhất
@router.post("/log")
async def receive_view_log(log_input: ViewLogInput, user_id: int = Depends(get_current_user)):
    # User xem trang chi tiết sự kiện (frontend gửi khi user rời trang).
    # user_id lấy từ JWT (Depends), không lấy từ body: không ai gửi log thay người khác được.
    #
    # Dùng async def (ngoại lệ của quy tắc "dùng def thường"):
    # hàm này KHÔNG chờ gì cả (chỉ bỏ log vào hàng đợi RAM bằng put_nowait),
    # nên chạy thẳng trên vòng lặp chính của server, không phải chuyển sang thread pool.
    # Đo trên máy 8 nhân: khoảng 1980 log/giây, so với khoảng 1300 log/giây khi dùng def thường.
    # Tuyệt đối không gọi DB hay đọc/ghi file trong hàm này, vì sẽ làm đứng cả server.
    return queue_one_log(
        user_id, "VIEW", log_input.event_id, log_input.view_seconds, log_input.session_id
    )


@router.post(
    "/internal/log", response_model=LogResponse, dependencies=[Depends(check_internal_key)]
)
async def receive_backend_log(log_input: BackendLogInput):
    # Backend báo user đặt vé (CHECKOUT) hoặc mua vé thành công (BUY).
    # Chỉ backend gọi được (X-Internal-Key), nên không ai tự gửi "đã mua vé" để gian lận điểm
    if log_input.user_id <= 0:
        raise HTTPException(status_code=400, detail="user_id không hợp lệ")
    if log_input.action not in BACKEND_ACTION_LIST:
        raise HTTPException(status_code=400, detail="action phải là CHECKOUT hoặc BUY")
    return queue_one_log(
        log_input.user_id, log_input.action, log_input.event_id, 0, log_input.session_id
    )


@router.get(
    "/queue-size", response_model=QueueSizeResponse, dependencies=[Depends(check_internal_key)]
)
def get_queue_size():
    # Xem hiện có bao nhiêu log đang chờ trong RAM
    return {"size": log_queue.qsize()}


# response_model_exclude_none=True: trường điểm nào API không dùng (None) thì không trả về


@router.get("/recommend/feed", response_model=FeedResponse, response_model_exclude_none=True)
def suggest_feed(
    part_of_sections: int = 0, session_id: str = "", user_id: int = Depends(get_optional_user)
):
    # Mục "Gợi ý cho bạn", 12 sự kiện mỗi part:
    #   part_of_sections = 0: mở phiên mới (6 sự kiện thích nhất + 6 sự kiện giống)
    #   bấm "Xem thêm": gọi lại với part_of_sections + 1 và session_id vừa nhận
    # Mỗi part ghi 1 log SHOW vào cùng phiên (kind FEED). Số part dùng để trừ điểm lấy từ
    # log SHOW do server ghi, không tin số client gửi
    session_id, part, event_list, has_more = get_feed_page(
        user_id, session_id, part_of_sections, time.time()
    )
    create_session(user_id, event_list, session_id, part, "FEED")
    return {
        "user_id": user_id,
        "session_id": session_id,
        "part": part,
        "has_more": has_more,
        "event_list": event_list,
    }


@router.get(
    "/recommend/similar/{event_id}",
    response_model=RecommendResponse,
    response_model_exclude_none=True,
)
def suggest_similar_events(
    event_id: int, top_k: int = DEFAULT_TOP_K, user_id: int = Depends(get_optional_user)
):
    # Sự kiện giống 1 sự kiện (mục "Có thể bạn cũng thích" ở trang chi tiết sự kiện).
    # Chỉ dựa vào vector
    event_list = get_similar_events(event_id, top_k)
    return make_recommend_response(user_id, event_list)


@router.get("/search", response_model=SearchResponse, response_model_exclude_none=True)
def search(q: str, top_k: int = 10, user_id: int = Depends(get_optional_user)):
    # Tìm sự kiện CHƯA KẾT THÚC bằng chữ: lai vector + từ khóa, gộp bằng RRF.
    # User đã đăng nhập: mở phiên tìm kiếm, bấm vào kết quả sẽ được cộng điểm thưởng
    query_text = q.strip()
    if query_text == "":
        return {"query": q, "session_id": "", "event_list": []}
    event_list = get_events_by_text(query_text, top_k)
    session_id = create_session(user_id, event_list, "", 0, "SEARCH")
    return {"query": q, "session_id": session_id, "event_list": event_list}


@router.get(
    "/vector-status",
    response_model=VectorStatusResponse,
    dependencies=[Depends(check_internal_key)],
)
def vector_status():
    # Đã có bao nhiêu sự kiện có vector,
    # còn bao nhiêu thư chưa đọc (sự kiện đang chờ tạo lại vector)
    return get_vector_status()
