# Kiểm tra câu SQL do AI viết TRƯỚC khi đưa xuống DB.
# Đây chỉ là lớp phụ (chặn sớm, báo lỗi dễ hiểu).
# Lớp bảo vệ chính nằm ở DB: tài khoản ai_readonly + Row Level Security + giao dịch READ ONLY
# (xem run_llm_sql trong repositories/organizer_chat_repository.py và sql/chat_setup.sql).

# thư viện: sqlglot - đọc câu SQL thành cây cú pháp để biết đó là loại câu gì
import sqlglot

# thư viện: sqlglot - các loại nút trong cây cú pháp (Query, Insert, Update, Delete...)
from sqlglot import expressions


def check_sql_is_select(sql_text: str) -> str:
    # Câu SQL chỉ được là ĐÚNG 1 câu SELECT. Trả về "" nếu hợp lệ, ngược lại trả về lý do bị chặn
    try:
        # hàm thư viện sqlglot: đọc chuỗi SQL theo cú pháp PostgreSQL, trả về danh sách các câu
        statement_list: list[expressions.Expr | None] = sqlglot.parse(sql_text, read="postgres")
    except sqlglot.errors.ParseError:
        return "Câu SQL sai cú pháp"

    if len(statement_list) != 1 or statement_list[0] is None:
        return "Chỉ được chạy 1 câu SQL"

    sql_statement: expressions.Expr = statement_list[0]
    # expressions.Query gồm SELECT, UNION, WITH ... SELECT
    if isinstance(sql_statement, expressions.Query) == False:
        return "Chỉ được dùng câu SELECT"

    # Chặn kiểu giấu lệnh ghi bên trong: WITH x AS (DELETE ... RETURNING *) SELECT ...
    # hàm thư viện sqlglot: tìm nút đầu tiên thuộc các loại lệnh ghi trong cả cây,
    # không có thì trả về None
    write_statement_node: expressions.Expression | None = sql_statement.find(
        expressions.Insert, expressions.Update, expressions.Delete, expressions.Merge
    )
    if write_statement_node is not None:
        return "Câu SQL có lệnh ghi dữ liệu"

    return ""
