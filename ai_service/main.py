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
# thư viện chuẩn Python: uuid - tạo mã phiên gợi ý không trùng
import uuid
# từ file: config.py - hàm make_folders (tạo thư mục), số gợi ý mặc định, danh sách hành động hợp lệ
from config import make_folders, DEFAULT_TOP_K, ALLOWED_ACTION_LIST
# từ file: log_queue.py - log_queue (hàng đợi RAM), stop_event (cờ dừng), writer_loop (việc của thread ghi file)
from log_queue import log_queue, stop_event, writer_loop
# từ file: recommend.py - 3 thành phần gợi ý
from recommend import get_interest_event_list, get_related_event_list, get_hot_event_list


@asynccontextmanager
async def lifespan(app):
    # --- Chạy khi app bật: tạo thư mục và bật thread ghi file ---
    make_folders()
    stop_event.clear()

    # hàm thư viện threading: tạo thread, giao cho nó chạy hàm writer_loop
    writer_thread = threading.Thread(target=writer_loop)
    # hàm thư viện threading: bắt đầu chạy thread
    writer_thread.start()

    yield

    # --- Chạy khi app tắt: giương cờ dừng, đợi thread ghi nốt log còn lại ---
    stop_event.set()
    # hàm thư viện threading: đợi thread chạy xong
    writer_thread.join()


app = FastAPI(title="EventHub AI - Recommendation", lifespan=lifespan)


class LogInput(BaseModel):
    user_id: int            # user_id phải là số, vì mình chia theo số dư
    event_id: int           # sự kiện user vừa xem
    action: str = "VIEW"    # hiện chỉ nhận VIEW
    dwell_seconds: int = 0  # user ở lại trang chi tiết bao nhiêu giây
    session_id: str = ""    # mã phiên gợi ý nếu user bấm từ card gợi ý, bấm từ chỗ khác thì để trống


def put_log_to_queue(log_data):
    # Bỏ log vào hàng đợi RAM. Trả về True nếu bỏ vào được, False nếu hàng đợi đầy
    try:
        # hàm thư viện queue: bỏ log vào hàng đợi, đầy thì báo lỗi ngay, không chờ
        log_queue.put_nowait(log_data)
    except queue.Full:
        return False
    return True


def create_recommend_session(user_id, event_list):
    # Tạo phiên gợi ý: ghi lại những sự kiện đã hiển thị cho user (đi qua hàng đợi, không ghi DB)
    # Sau SESSION_CLOSE_MINUTES phút, sự kiện nào trong phiên không được bấm sẽ bị trừ điểm
    if user_id <= 0:
        return ""
    if len(event_list) == 0:
        return ""

    shown_event_id_list = []
    for event_data in event_list:
        shown_event_id_list.append(event_data["id"])

    # hàm thư viện uuid: tạo mã ngẫu nhiên không trùng, lấy dạng chuỗi hex 32 ký tự
    session_id = uuid.uuid4().hex
    log_data = {
        "user_id": user_id,
        "action": "IMPRESSION",
        "session_id": session_id,
        "shown_event_ids": shown_event_id_list,
        "time": time.time(),
    }

    # Hàng đợi đầy thì vẫn trả gợi ý cho user, chỉ là phiên này không được tính
    if put_log_to_queue(log_data) == False:
        return ""
    return session_id


@app.post("/log")
def receive_log(log_input: LogInput):
    # --- Bước 1: kiểm tra dữ liệu ---
    if log_input.user_id <= 0:
        # Khách chưa đăng nhập thì không tính điểm
        return {"status": "ignored"}
    if log_input.action not in ALLOWED_ACTION_LIST:
        raise HTTPException(status_code=400, detail="action không hợp lệ")

    dwell_seconds = log_input.dwell_seconds
    if dwell_seconds < 0:
        dwell_seconds = 0

    # --- Bước 2: đổi thành dict gọn, thêm thời gian nhận ---
    log_data = {
        "user_id": log_input.user_id,
        "action": log_input.action,
        "event_id": log_input.event_id,
        "dwell_seconds": dwell_seconds,
        "session_id": log_input.session_id,
        "time": time.time(),
    }

    # --- Bước 3: bỏ vào hàng đợi RAM, không ghi file/DB ở đây nên trả lời rất nhanh ---
    if put_log_to_queue(log_data) == False:
        raise HTTPException(status_code=503, detail="Hàng đợi đầy, thử lại sau")
    return {"status": "queued"}


@app.get("/queue-size")
def get_queue_size():
    # Xem hiện có bao nhiêu log đang chờ trong RAM
    return {"size": log_queue.qsize()}


@app.get("/recommend/interest/{user_id}")
def recommend_interest_events(user_id: int, top_k: int = DEFAULT_TOP_K):
    # Thành phần 1: sự kiện user đang quan tâm (chưa kết thúc)
    if user_id <= 0:
        return {"user_id": user_id, "session_id": "", "event_list": []}

    event_list = get_interest_event_list(user_id, top_k, time.time())
    session_id = create_recommend_session(user_id, event_list)
    return {"user_id": user_id, "session_id": session_id, "event_list": event_list}


@app.get("/recommend/related/{user_id}")
def recommend_related_events(user_id: int, top_k: int = DEFAULT_TOP_K):
    # Thành phần 2: sự kiện liên quan tới sự kiện user đang quan tâm (chưa kết thúc)
    if user_id <= 0:
        return {"user_id": user_id, "session_id": "", "event_list": []}

    event_list = get_related_event_list(user_id, top_k, time.time())
    session_id = create_recommend_session(user_id, event_list)
    return {"user_id": user_id, "session_id": session_id, "event_list": event_list}


@app.get("/recommend/hot")
def recommend_hot_events(user_id: int = 0, top_k: int = DEFAULT_TOP_K):
    # Thành phần 3: sự kiện đang hot (vé bán / số ngày mở bán), khách chưa đăng nhập cũng xem được
    event_list = get_hot_event_list(user_id, top_k, time.time())
    session_id = create_recommend_session(user_id, event_list)
    return {"user_id": user_id, "session_id": session_id, "event_list": event_list}
