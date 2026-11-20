# Chạy: uvicorn main:app --port 8000   (chạy trong thư mục ai_service, mở thêm 1 cửa sổ: python worker.py)

# thư viện: fastapi - tạo app web (FastAPI) và báo lỗi HTTP (HTTPException)
from fastapi import FastAPI, HTTPException
# thư viện: pydantic - khai báo dạng dữ liệu nhận vào (BaseModel)
from pydantic import BaseModel
# thư viện chuẩn Python: contextlib - dùng cho lifespan (chạy code lúc bật/tắt app)
from contextlib import asynccontextmanager
# thư viện chuẩn Python: queue - dùng để bắt lỗi hàng đợi đầy (queue.Full)
import queue
# thư viện chuẩn Python: threading - tạo thread ghi file
import threading
# thư viện chuẩn Python: time - lấy thời gian nhận log
import time
# thư viện chuẩn Python: uuid - tạo mã phiên gợi ý không bị trùng
import uuid
# từ file: config.py - hàm make_folders (tạo thư mục), số gợi ý mặc định, danh sách hành động hợp lệ, bật/tắt embedding
from config import make_folders, DEFAULT_TOP_K, ALLOWED_ACTION_LIST, EMBEDDING_ENABLED
# từ file: log_queue.py - log_queue (hàng đợi RAM), stop_event (cờ dừng), writer_loop (việc của thread ghi file)
from log_queue import log_queue, stop_event, writer_loop
# từ file: recommend.py - 3 phần gợi ý, sự kiện giống 1 sự kiện, tìm kiếm bằng chữ
from recommend import get_interested_events, get_related_events, get_hot_events, get_similar_events, search_events
# từ file: event_vector_sync.py - thread giữ vector sự kiện khớp với DB (theo log sửa sự kiện của admin/nhà tổ chức)
from event_vector_sync import event_vector_loop
# từ file: vector_store.py - đếm số sự kiện đã có vector
from vector_store import count_vectors
# từ file: db.py - lấy thông tin hiển thị của sự kiện, đếm số sự kiện đang chờ tạo vector
from db import get_not_ended_events_by_ids, run_query


@asynccontextmanager
async def lifespan(app):
    # --- Chạy khi app bật: tạo thư mục và bật thread ghi file ---
    make_folders()
    stop_event.clear()

    # hàm thư viện threading: tạo thread, giao cho nó chạy hàm writer_loop
    writer_thread = threading.Thread(target=writer_loop)
    # hàm thư viện threading: bắt đầu chạy thread
    writer_thread.start()

    # Bật thread tạo/cập nhật vector sự kiện (nạp model embedding, mã hóa sự kiện mới/vừa sửa)
    vector_stop_event = threading.Event()
    if EMBEDDING_ENABLED == True:
        # daemon=True: thread đang mã hóa dở thì tắt app vẫn tắt được (lần sau tự làm lại vì log vẫn là PENDING)
        vector_thread = threading.Thread(target=event_vector_loop, args=(vector_stop_event,), daemon=True)
        vector_thread.start()

    yield

    vector_stop_event.set()

    # --- Chạy khi app tắt: giương cờ dừng, đợi thread ghi nốt log còn lại ---
    stop_event.set()
    # hàm thư viện threading: đợi thread chạy xong
    writer_thread.join()


app = FastAPI(title="EventHub AI - Recommendation", lifespan=lifespan)


class LogInput(BaseModel):
    user_id: int           # user_id phải là số, vì mình chia theo số dư
    event_id: int          # sự kiện user vừa tương tác
    action: str = "VIEW"   # VIEW (xem), CHECKOUT (bắt đầu đặt vé), BUY (mua thành công)
    view_seconds: int = 0  # chỉ dùng cho VIEW: user ở lại trang chi tiết sự kiện bao nhiêu giây
    session_id: str = ""   # mã phiên gợi ý nếu user bấm từ card gợi ý, bấm từ chỗ khác thì để trống


def add_log_to_queue(log_data):
    # Bỏ log vào hàng đợi RAM. Trả về True nếu bỏ vào được, False nếu hàng đợi đầy
    try:
        # hàm thư viện queue: bỏ log vào hàng đợi, đầy thì báo lỗi ngay, không chờ
        log_queue.put_nowait(log_data)
    except queue.Full:
        return False
    return True


def create_session(user_id, event_list):
    # Tạo phiên gợi ý: ghi lại những sự kiện vừa cho user xem (log SHOW, đi qua hàng đợi, không ghi DB).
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


@app.post("/log")
async def receive_log(log_input: LogInput):
    # Dùng async def (ngoại lệ của quy tắc "dùng def thường"): hàm này KHÔNG chờ gì cả (chỉ bỏ log vào hàng đợi RAM
    # bằng put_nowait), nên chạy thẳng trên vòng lặp chính của server, không phải chuyển sang thread pool.
    # Đo thực tế trên máy 8 nhân: nhận được khoảng 1980 log/giây, so với khoảng 1300 log/giây khi dùng def thường.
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

    # --- Bước 3: bỏ vào hàng đợi RAM, không ghi file hay DB ở đây nên trả lời rất nhanh ---
    if add_log_to_queue(log_data) == False:
        raise HTTPException(status_code=503, detail="Hàng đợi đầy, thử lại sau")
    return {"status": "queued"}


@app.get("/queue-size")
def get_queue_size():
    # Xem hiện có bao nhiêu log đang chờ trong RAM
    return {"size": log_queue.qsize()}


@app.get("/recommend/interest/{user_id}")
def suggest_interested_events(user_id: int, top_k: int = DEFAULT_TOP_K):
    # Phần 1: sự kiện user đang quan tâm (chưa kết thúc)
    if user_id <= 0:
        return {"user_id": user_id, "session_id": "", "event_list": []}

    event_list = get_interested_events(user_id, top_k, time.time())
    session_id = create_session(user_id, event_list)
    return {"user_id": user_id, "session_id": session_id, "event_list": event_list}


@app.get("/recommend/related/{user_id}")
def suggest_related_events(user_id: int, top_k: int = DEFAULT_TOP_K):
    # Phần 2: sự kiện liên quan tới sự kiện user đang quan tâm (chưa kết thúc)
    if user_id <= 0:
        return {"user_id": user_id, "session_id": "", "event_list": []}

    event_list = get_related_events(user_id, top_k, time.time())
    session_id = create_session(user_id, event_list)
    return {"user_id": user_id, "session_id": session_id, "event_list": event_list}


@app.get("/recommend/hot")
def suggest_hot_events(user_id: int = 0, top_k: int = DEFAULT_TOP_K):
    # Phần 3: sự kiện đang hot (vé đã bán / số ngày mở bán), khách chưa đăng nhập cũng xem được
    event_list = get_hot_events(user_id, top_k, time.time())
    session_id = create_session(user_id, event_list)
    return {"user_id": user_id, "session_id": session_id, "event_list": event_list}


@app.get("/recommend/similar/{event_id}")
def suggest_similar_events(event_id: int, user_id: int = 0, top_k: int = DEFAULT_TOP_K):
    # Sự kiện giống 1 sự kiện (mục "Có thể bạn cũng thích" ở trang chi tiết sự kiện), chỉ dựa vào vector
    event_list = get_similar_events(event_id, top_k)
    session_id = create_session(user_id, event_list)
    return {"user_id": user_id, "session_id": session_id, "event_list": event_list}


@app.get("/search")
def search(q: str, top_k: int = 10):
    # Tìm sự kiện CHƯA KẾT THÚC bằng chữ: lai vector + từ khóa, gộp bằng RRF
    query_text = q.strip()
    if query_text == "":
        return {"query": q, "event_list": []}

    ranked_list = search_events(query_text, top_k, True)

    id_list = []
    for ranked in ranked_list:
        id_list.append(ranked[1])
    event_list = get_not_ended_events_by_ids(id_list)

    # Kèm điểm để dễ kiểm tra: điểm RRF, hạng theo vector, hạng theo từ khóa (0 = không có trong bảng đó)
    ranked_by_id = {}
    for ranked in ranked_list:
        ranked_by_id[ranked[1]] = ranked
    for event_data in event_list:
        ranked = ranked_by_id[event_data["id"]]
        event_data["searchScore"] = round(ranked[0], 5)
        event_data["vectorRank"] = ranked[2]
        event_data["keywordRank"] = ranked[3]
    return {"query": q, "event_list": event_list}


@app.get("/vector-status")
def get_vector_status():
    # Xem đã có bao nhiêu sự kiện có vector và còn bao nhiêu sự kiện đang chờ tạo lại vector
    row_list = run_query("SELECT COUNT(*) AS pending_count FROM event_ai_sync_logs WHERE status = 'PENDING'", {})
    return {"vector_count": count_vectors(), "pending_change_count": row_list[0]["pending_count"]}
