# Hàm chạy SQL dùng chung cho mọi repository (tài khoản backend DB_CONFIG).
# Riêng câu SQL do AI viết thì KHÔNG dùng các hàm này,
# mà dùng run_llm_sql trong chat_repository.py (tài khoản chỉ đọc).

# thư viện chuẩn Python: threading - khóa khi nhiều thread cùng tạo bể kết nối
import threading

# thư viện: psycopg2 - kết nối PostgreSQL
import psycopg2

# thư viện: psycopg2 - RealDictCursor trả mỗi dòng dạng dict (lấy giá trị bằng tên cột)
from psycopg2.extras import RealDictCursor

# từ file: config.py - thông tin kết nối DB
from config import DB_CONFIG

# DB lưu giờ UTC, nên "bây giờ" cũng phải lấy theo giờ UTC
NOW_UTC = "(CURRENT_TIMESTAMP AT TIME ZONE 'UTC')"


# thư viện: psycopg2 - bể kết nối dùng chung cho nhiều thread
from psycopg2 import pool

# Bể kết nối: mở 1 kết nối mới mất khoảng 0.17 giây (PostgreSQL 18 xác thực mật khẩu bằng
# SCRAM), 1 lần tìm kiếm chạy 4-5 câu SQL nên chậm thêm gần 1 giây. Giữ sẵn kết nối để dùng lại.
# psycopg2 chỉ giữ lại tối đa POOL_KEEP_CONNECTIONS kết nối khi trả về bể, dư thì đóng
POOL_KEEP_CONNECTIONS = 4
POOL_MAX_CONNECTIONS = 10
connection_pool = None
pool_lock = threading.Lock()


def get_connection():
    # Lấy 1 kết nối từ bể (tạo bể ở lần gọi đầu tiên). Bể hết chỗ thì mở kết nối riêng
    global connection_pool
    with pool_lock:
        if connection_pool is None:
            connection_pool = pool.ThreadedConnectionPool(
                POOL_KEEP_CONNECTIONS, POOL_MAX_CONNECTIONS, **DB_CONFIG
            )
    try:
        return connection_pool.getconn()
    except pool.PoolError:
        return psycopg2.connect(**DB_CONFIG)


def release_connection(connection, broken):
    # Trả kết nối về bể. Kết nối lỗi (DB khởi động lại...) thì đóng hẳn, lần sau bể mở cái mới
    try:
        if not broken and not connection.closed:
            # Kết thúc giao dịch đang mở để lần dùng sau bắt đầu sạch
            connection.rollback()
        connection_pool.putconn(connection, close=broken or bool(connection.closed))
    except (pool.PoolError, KeyError):
        # Kết nối mở riêng (không thuộc bể)
        connection.close()
    except psycopg2.Error:
        connection_pool.putconn(connection, close=True)


def run_query(sql, params):
    # Chạy 1 câu SELECT và trả về list các dòng (mỗi dòng là dict)
    connection = get_connection()
    broken = True
    try:
        # RealDictCursor: mỗi dòng là dict (lấy giá trị bằng tên cột)
        with connection.cursor(cursor_factory=RealDictCursor) as cursor:
            # hàm thư viện psycopg2: chạy câu SQL,
            # truyền tham số riêng (tránh lỗi bảo mật SQL injection)
            cursor.execute(sql, params)
            # hàm thư viện psycopg2: lấy hết kết quả
            row_list = cursor.fetchall()
        broken = False
    finally:
        release_connection(connection, broken)
    return row_list


def run_update(sql, params):
    # Chạy 1 câu UPDATE / INSERT / DELETE rồi lưu lại
    connection = get_connection()
    broken = True
    try:
        with connection.cursor() as cursor:
            # hàm thư viện psycopg2: chạy câu SQL, truyền tham số riêng
            cursor.execute(sql, params)
        # hàm thư viện psycopg2: lưu thay đổi
        connection.commit()
        broken = False
    finally:
        release_connection(connection, broken)


def run_insert(sql, params):
    # Chạy 1 câu INSERT ... RETURNING id, lưu lại, rồi trả về id của dòng vừa thêm
    connection = get_connection()
    broken = True
    try:
        with connection.cursor() as cursor:
            # hàm thư viện psycopg2: chạy câu SQL, truyền tham số riêng
            cursor.execute(sql, params)
            # hàm thư viện psycopg2: lấy dòng kết quả đầu tiên, cột đầu tiên chính là id vừa tạo
            new_id = cursor.fetchone()[0]
        # hàm thư viện psycopg2: lưu thay đổi
        connection.commit()
        broken = False
    finally:
        release_connection(connection, broken)
    return new_id


def run_insert_row(sql, params):
    # Chạy 1 câu INSERT ... RETURNING <các cột>, lưu lại, rồi trả về dòng vừa thêm (dict)
    connection = get_connection()
    broken = True
    try:
        with connection.cursor(cursor_factory=RealDictCursor) as cursor:
            cursor.execute(sql, params)
            new_row = cursor.fetchone()
        connection.commit()
        broken = False
    finally:
        release_connection(connection, broken)
    return new_row
