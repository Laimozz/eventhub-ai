# Chuẩn bị DB cho chatbot AI (chạy 1 lần, chạy lại cũng không sao):
#   1. Tạo tài khoản ai_readonly (mật khẩu lấy từ AI_READONLY_DB_PASSWORD trong .env),
#      chưa có thì tạo, có rồi thì đổi mật khẩu
#   2. Chạy sql/chat_setup.sql: tạo 4 bảng mới, cấp quyền chỉ đọc, bật Row Level Security
# Chạy (trong thư mục ai_service): python setup_chat_db.py
# Phải chạy bằng tài khoản quản trị DB (DB_USER trong config.py, mặc định postgres).

# thư viện chuẩn Python: typing - TextIO (kiểu của file chữ đang mở)
from typing import TextIO

# thư viện chuẩn Python: os - đường dẫn file
import os

# thư viện: psycopg2 - kết nối PostgreSQL
import psycopg2

# thư viện: psycopg2 - ghép tên và giá trị vào câu SQL một cách an toàn (không bị SQL injection)
from psycopg2 import sql

# từ file: config.py - kết nối bằng tài khoản quản trị, thông tin tài khoản ai_readonly
from config import DB_CONFIG, AI_READONLY_DB_CONFIG

SQL_FILE_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "sql", "chat_setup.sql")


def create_or_update_readonly_user(db_cursor: psycopg2.extensions.cursor) -> None:
    # Tạo tài khoản đăng nhập ai_readonly, hoặc đổi mật khẩu nếu đã có
    user_name: str = str(AI_READONLY_DB_CONFIG["user"])
    password_text: str = str(AI_READONLY_DB_CONFIG["password"])
    db_cursor.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (user_name,))
    if db_cursor.fetchone() is None:
        command_text: str = "CREATE ROLE {} LOGIN PASSWORD {}"
    else:
        command_text = "ALTER ROLE {} LOGIN PASSWORD {}"
    # hàm thư viện psycopg2: Identifier = tên (tài khoản),
    # Literal = giá trị (mật khẩu), tự thêm dấu nháy đúng cách
    db_cursor.execute(
        sql.SQL(command_text).format(sql.Identifier(user_name), sql.Literal(password_text))
    )
    # Cho phép kết nối vào database này
    db_cursor.execute(
        sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(
            sql.Identifier(DB_CONFIG["database"]), sql.Identifier(user_name)
        )
    )


def main() -> None:
    if AI_READONLY_DB_CONFIG["password"] == "":
        print("Chưa đặt AI_READONLY_DB_PASSWORD trong .env")
        return

    # hàm thư viện psycopg2: mở kết nối bằng tài khoản quản trị
    db_connection: psycopg2.extensions.connection = psycopg2.connect(**DB_CONFIG)
    try:
        db_cursor: psycopg2.extensions.cursor
        with db_connection.cursor() as db_cursor:
            create_or_update_readonly_user(db_cursor)
            sql_file: TextIO
            with open(SQL_FILE_PATH, encoding="utf-8") as sql_file:
                # hàm thư viện psycopg2: chạy cả file SQL (nhiều câu) trong cùng 1 giao dịch
                db_cursor.execute(sql_file.read())
        # hàm thư viện psycopg2: lưu tất cả. Có lỗi ở bất kỳ câu nào thì không câu nào được lưu
        db_connection.commit()
        print("Đã chuẩn bị xong DB cho chatbot trên database", DB_CONFIG["database"])
    finally:
        db_connection.close()


if __name__ == "__main__":
    main()
