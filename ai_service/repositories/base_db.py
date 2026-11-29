# Hàm chạy SQL dùng chung cho mọi repository (tài khoản backend DB_CONFIG).
# Riêng câu SQL do AI viết thì KHÔNG dùng các hàm này,
# mà dùng run_llm_sql trong chat_repository.py (tài khoản chỉ đọc).

# thư viện: psycopg2 - kết nối PostgreSQL
import psycopg2

# thư viện: psycopg2 - RealDictCursor trả mỗi dòng dạng dict (lấy giá trị bằng tên cột)
from psycopg2.extras import RealDictCursor

# từ file: config.py - thông tin kết nối DB
from config import DB_CONFIG

# DB lưu giờ UTC, nên "bây giờ" cũng phải lấy theo giờ UTC
NOW_UTC = "(CURRENT_TIMESTAMP AT TIME ZONE 'UTC')"


def run_query(sql, params):
    # Chạy 1 câu SELECT và trả về list các dòng (mỗi dòng là dict)
    # hàm thư viện psycopg2: mở kết nối tới DB
    connection = psycopg2.connect(cursor_factory=RealDictCursor, **DB_CONFIG)
    try:
        with connection.cursor() as cursor:
            # hàm thư viện psycopg2: chạy câu SQL,
            # truyền tham số riêng (tránh lỗi bảo mật SQL injection)
            cursor.execute(sql, params)
            # hàm thư viện psycopg2: lấy hết kết quả
            row_list = cursor.fetchall()
    finally:
        # hàm thư viện psycopg2: đóng kết nối
        connection.close()
    return row_list


def run_update(sql, params):
    # Chạy 1 câu UPDATE / INSERT / DELETE rồi lưu lại
    # hàm thư viện psycopg2: mở kết nối tới DB
    connection = psycopg2.connect(**DB_CONFIG)
    try:
        with connection.cursor() as cursor:
            # hàm thư viện psycopg2: chạy câu SQL, truyền tham số riêng
            cursor.execute(sql, params)
        # hàm thư viện psycopg2: lưu thay đổi
        connection.commit()
    finally:
        # hàm thư viện psycopg2: đóng kết nối
        connection.close()


def run_insert(sql, params):
    # Chạy 1 câu INSERT ... RETURNING id, lưu lại, rồi trả về id của dòng vừa thêm
    # hàm thư viện psycopg2: mở kết nối tới DB
    connection = psycopg2.connect(**DB_CONFIG)
    try:
        with connection.cursor() as cursor:
            # hàm thư viện psycopg2: chạy câu SQL, truyền tham số riêng
            cursor.execute(sql, params)
            # hàm thư viện psycopg2: lấy dòng kết quả đầu tiên, cột đầu tiên chính là id vừa tạo
            new_id = cursor.fetchone()[0]
        # hàm thư viện psycopg2: lưu thay đổi
        connection.commit()
    finally:
        # hàm thư viện psycopg2: đóng kết nối
        connection.close()
    return new_id
