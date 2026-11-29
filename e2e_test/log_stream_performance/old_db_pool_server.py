# CÁCH CŨ CÓ CẢI TIẾN (chỉ dùng để so sánh): vẫn ghi thẳng vào DB, nhưng dùng POOL kết nối
# (mở sẵn vài kết nối rồi dùng lại, không mở kết nối mới cho mỗi request).
# Mục đích: trả lời câu hỏi "nếu dùng pool thì ghi DB có đủ nhanh không?".
# Mỗi log vẫn phải INSERT + COMMIT xuống ổ đĩa nên vẫn chậm hơn cách stream.
#
# Chạy (run_e2e_test.py tự chạy): uvicorn old_db_pool_server:app --port 8803

# thư viện: fastapi - tạo app web
from fastapi import FastAPI

# thư viện: pydantic - khai báo dạng dữ liệu nhận vào
from pydantic import BaseModel

# thư viện: psycopg2 - pool kết nối PostgreSQL dùng chung cho nhiều thread
from psycopg2.pool import ThreadedConnectionPool

# thư viện chuẩn Python: threading - Semaphore để request chờ khi pool đang hết kết nối rảnh
import threading

# từ file: test_config.py - tên database test, số kết nối trong pool, hàm lấy thông tin kết nối
from test_config import TEST_DB_NAME, DB_POOL_SIZE, get_db_config

# hàm thư viện psycopg2: tạo pool, mở sẵn DB_POOL_SIZE kết nối
connection_pool = ThreadedConnectionPool(DB_POOL_SIZE, DB_POOL_SIZE, **get_db_config(TEST_DB_NAME))

# Pool của psycopg2 báo lỗi ngay khi hết kết nối rảnh,
# nên dùng Semaphore để request XẾP HÀNG chờ thay vì lỗi
# hàm thư viện threading: tạo "vé vào cửa", chỉ có DB_POOL_SIZE vé
pool_ticket = threading.BoundedSemaphore(DB_POOL_SIZE)

app = FastAPI(title="Cách cũ có pool - ghi log thẳng vào DB")


class LogInput(BaseModel):
    # Giống hệt LogInput của cách mới để các bên nhận cùng 1 dữ liệu
    user_id: int
    event_id: int
    action: str = "VIEW"
    view_seconds: int = 0
    session_id: str = ""


@app.post("/log")
def receive_log(log_input: LogInput):
    # Mượn 1 kết nối trong pool -> INSERT -> COMMIT -> trả kết nối lại cho pool
    sql = """
    INSERT INTO user_event_interactions_old
        (users_id, events_id, interaction_type, dwell_seconds, rec_session_id, created_at)
    VALUES (%s, %s, %s, %s, %s, CURRENT_TIMESTAMP)
    RETURNING id
    """
    # hàm thư viện threading: lấy 1 vé, hết vé thì chờ
    pool_ticket.acquire()
    try:
        # hàm thư viện psycopg2: mượn 1 kết nối rảnh trong pool
        connection = connection_pool.getconn()
        try:
            with connection.cursor() as cursor:
                cursor.execute(
                    sql,
                    (
                        log_input.user_id,
                        log_input.event_id,
                        log_input.action,
                        log_input.view_seconds,
                        log_input.session_id,
                    ),
                )
                new_row = cursor.fetchone()
            # hàm thư viện psycopg2: lưu hẳn vào ổ đĩa
            connection.commit()
        finally:
            # hàm thư viện psycopg2: trả kết nối lại cho pool
            connection_pool.putconn(connection)
    finally:
        # hàm thư viện threading: trả vé
        pool_ticket.release()

    return {"status": "saved", "id": new_row[0]}


@app.get("/queue-size")
def get_queue_size():
    # Có cho giống server cách mới (để file test kiểm tra server đã chạy chưa)
    return {"size": 0}
