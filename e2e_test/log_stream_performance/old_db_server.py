# CÁCH CŨ (chỉ dùng để so sánh khi bảo vệ đồ án, KHÔNG dùng trong dự án):
# mỗi request /log mở 1 kết nối DB, INSERT 1 dòng, COMMIT, đóng kết nối
# (giống hàm insert_interaction_log của code cũ).
#
# Chạy (run_e2e_test.py tự chạy): uvicorn old_db_server:app --port 8801

# thư viện: fastapi - tạo app web
from fastapi import FastAPI

# thư viện: pydantic - khai báo dạng dữ liệu nhận vào
from pydantic import BaseModel

# thư viện: psycopg2 - kết nối PostgreSQL
import psycopg2

# từ file: test_config.py - tên database test và hàm lấy thông tin kết nối
from test_config import TEST_DB_NAME, get_db_config

DB_CONFIG = get_db_config(TEST_DB_NAME)

app = FastAPI(title="Cách cũ - ghi log thẳng vào DB")


class LogInput(BaseModel):
    # Giống hệt LogInput của cách mới để 2 bên nhận cùng 1 dữ liệu
    user_id: int
    event_id: int
    action: str = "VIEW"
    view_seconds: int = 0
    session_id: str = ""


@app.post("/log")
def receive_log(log_input: LogInput):
    # Mỗi log là 1 lần: mở kết nối -> INSERT -> COMMIT -> đóng kết nối
    sql = """
    INSERT INTO user_event_interactions_old
        (users_id, events_id, interaction_type, dwell_seconds, rec_session_id, created_at)
    VALUES (%s, %s, %s, %s, %s, CURRENT_TIMESTAMP)
    RETURNING id
    """
    # hàm thư viện psycopg2: mở kết nối tới DB
    connection = psycopg2.connect(**DB_CONFIG)
    try:
        with connection.cursor() as cursor:
            # hàm thư viện psycopg2: chạy câu INSERT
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
            # hàm thư viện psycopg2: lấy id vừa thêm
            new_row = cursor.fetchone()
        # hàm thư viện psycopg2: lưu hẳn vào ổ đĩa
        connection.commit()
    finally:
        # hàm thư viện psycopg2: đóng kết nối
        connection.close()

    return {"status": "saved", "id": new_row[0]}


@app.get("/queue-size")
def get_queue_size():
    # Có cho giống server cách mới
    # (để file test kiểm tra server đã chạy chưa). Cách cũ không có hàng đợi.
    return {"size": 0}
