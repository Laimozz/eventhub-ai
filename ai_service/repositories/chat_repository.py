# Tầng SQL của chatbot AI cho nhà tổ chức: chạy SQL do AI viết,
# cuộc trò chuyện, tin nhắn, quota token, log câu hỏi.
# Nghiệp vụ ở services/chat_service.py, controller ở routers/chat_router.py.

# thư viện: psycopg2 - kết nối PostgreSQL
import psycopg2

# thư viện chuẩn Python: json - đọc câu trả lời đã lưu dạng JSON (kèm SQL, bảng kết quả)
import json

# thư viện: psycopg2 - RealDictCursor trả mỗi dòng dạng dict (lấy giá trị bằng tên cột)
from psycopg2.extras import RealDictCursor

# từ file: config.py - tài khoản DB chỉ đọc
from config import AI_READONLY_DB_CONFIG

# từ file: repositories/base_db.py - hàm chạy SQL dùng chung (tài khoản backend), giờ UTC
from repositories.base_db import run_query, run_update, run_insert, NOW_UTC

# ====== Hằng số chỉ dùng trong file này ======
LLM_SQL_TIMEOUT_MS = 3000  # câu SQL chạy quá 3 giây thì DB tự hủy
LLM_SQL_MAX_ROWS = 200  # chỉ lấy tối đa 200 dòng kết quả
FREE_MONTHLY_TOKENS = 200000  # nhà tổ chức chưa mua gói thì mỗi tháng được 200 nghìn token

# Ghi chú: f-string chỉ dùng để chèn hằng số NOW_UTC và đoạn điều kiện cố định viết trong code.
# Giá trị do người dùng gửi lên luôn truyền qua tham số %(...)s, không bao giờ ghép vào chuỗi.

# --------------------------------------------------------------------------------------------
# Chạy câu SQL do AI viết
# --------------------------------------------------------------------------------------------


def run_llm_sql(sql, organizer_id):
    # Chạy câu SQL do AI viết, bằng tài khoản ai_readonly (KHÔNG dùng tài khoản postgres).
    # DB tự lọc dữ liệu theo organizer_id nhờ Row Level Security (sql/chat_setup.sql),
    # nên câu SQL có viết gì cũng không thấy được dữ liệu của nhà tổ chức khác.
    # hàm thư viện psycopg2: mở kết nối bằng tài khoản chỉ đọc
    connection = psycopg2.connect(cursor_factory=RealDictCursor, **AI_READONLY_DB_CONFIG)
    try:
        with connection.cursor() as cursor:
            # Giao dịch chỉ đọc: có lọt câu UPDATE/DELETE thì DB cũng từ chối
            # (phải là câu đầu tiên của giao dịch)
            cursor.execute("SET TRANSACTION READ ONLY")
            # Câu chạy quá LLM_SQL_TIMEOUT_MS mili giây thì DB tự hủy
            # (chống câu SQL nặng làm treo DB)
            cursor.execute("SET LOCAL statement_timeout = %s", (int(LLM_SQL_TIMEOUT_MS),))
            # Báo cho RLS biết nhà tổ chức nào đang hỏi.
            # SET LOCAL: chỉ có hiệu lực trong giao dịch này
            cursor.execute("SET LOCAL app.organizer_id = %s", (str(int(organizer_id)),))
            # Bọc câu của AI vào trong 1 subquery. Nếu câu SQL lọt qua sql_guard thì DB vẫn chặn:
            #   - chen câu thứ 2 để đổi nhà tổ chức ("SELECT ...; SET app.organizer_id = '3'")
            #     -> lỗi cú pháp
            #   - câu ghi giấu trong WITH (DELETE ... RETURNING)
            #     -> PostgreSQL không cho câu ghi nằm trong subquery
            # LIMIT cũng do DB làm luôn.
            # Không truyền tham số: dấu % trong câu SQL của AI (ví dụ LIKE '%abc%') giữ nguyên
            cursor.execute(
                "SELECT * FROM (\n" + sql + "\n) AS llm_result LIMIT " + str(int(LLM_SQL_MAX_ROWS))
            )
            # hàm thư viện psycopg2: lấy hết kết quả (đã giới hạn bằng LIMIT)
            return cursor.fetchall()
    finally:
        # Luôn hủy giao dịch rồi đóng kết nối: không có gì được ghi lại
        connection.rollback()
        connection.close()


# --------------------------------------------------------------------------------------------
# Cuộc trò chuyện và tin nhắn
# (bảng ai_conversations, ai_messages; cột users_id = id nhà tổ chức)
# Bảng dùng chung với chatbot của backend: chỉ đọc/ghi dòng owner_role = 'ORGANIZER', source = 'AI_SERVICE'
# --------------------------------------------------------------------------------------------


def create_conversation(organizer_id, title):
    # Tạo 1 cuộc trò chuyện mới, trả về id
    sql = f"""
    INSERT INTO ai_conversations (users_id, owner_role, source, title, created_at, updated_at)
    VALUES (%(organizer_id)s, 'ORGANIZER', 'AI_SERVICE', %(title)s, {NOW_UTC}, {NOW_UTC})
    RETURNING id
    """
    return run_insert(sql, {"organizer_id": organizer_id, "title": title})


def is_conversation_owner(conversation_id, organizer_id):
    # Cuộc trò chuyện có đúng là của nhà tổ chức này không
    # (chặn đọc chat của người khác)
    sql = """
    SELECT 1 FROM ai_conversations
    WHERE id = %(conversation_id)s AND users_id = %(organizer_id)s
      AND owner_role = 'ORGANIZER' AND source = 'AI_SERVICE'
    """
    params = {"conversation_id": conversation_id, "organizer_id": organizer_id}
    row_list = run_query(sql, params)
    return len(row_list) > 0


def get_conversations(organizer_id, limit):
    # Danh sách cuộc trò chuyện của nhà tổ chức, cái mới nói chuyện xếp trên
    sql = """
    SELECT id, title, created_at, updated_at
    FROM ai_conversations
    WHERE users_id = %(organizer_id)s AND owner_role = 'ORGANIZER' AND source = 'AI_SERVICE'
    ORDER BY updated_at DESC, id DESC
    LIMIT %(limit)s
    """
    return run_query(sql, {"organizer_id": organizer_id, "limit": limit})


def save_message(conversation_id, role, content):
    # Lưu 1 tin nhắn (role = "user" hoặc "assistant"),
    # đồng thời cập nhật giờ sửa của cuộc trò chuyện. Trả về id tin nhắn
    sql = f"""
    INSERT INTO ai_messages (ai_conversations_id, role, content, created_at)
    VALUES (%(conversation_id)s, %(role)s, %(content)s, {NOW_UTC})
    RETURNING id
    """
    params = {"conversation_id": conversation_id, "role": role, "content": content}
    message_id = run_insert(sql, params)

    update_sql = f"""
    UPDATE ai_conversations SET updated_at = {NOW_UTC}
    WHERE id = %(conversation_id)s
    """
    run_update(update_sql, {"conversation_id": conversation_id})
    return message_id


def get_messages_before(conversation_id, before_id, limit):
    # Lấy `limit` tin nhắn ngay trước tin nhắn before_id
    # (phân trang kiểu con trỏ, dùng khi cuộn lên).
    # before_id = 0: lấy các tin nhắn mới nhất.
    # Kết quả xếp cũ -> mới như màn hình chat
    before_condition = ""
    if before_id > 0:
        before_condition = "AND id < %(before_id)s"
    sql = f"""
    SELECT id, role, content, created_at
    FROM ai_messages
    WHERE ai_conversations_id = %(conversation_id)s {before_condition}
    ORDER BY id DESC
    LIMIT %(limit)s
    """
    params = {"conversation_id": conversation_id, "before_id": before_id, "limit": limit}
    row_list = run_query(sql, params)
    # hàm có sẵn của Python: đảo ngược danh sách
    # (lấy mới -> cũ cho nhanh, rồi đảo lại thành cũ -> mới)
    row_list.reverse()
    message_list = []
    for row in row_list:
        message_list.append(read_saved_message(row))
    return message_list


def read_saved_message(row):
    # Câu trả lời của AI được lưu dạng JSON {"message", "type", "sql", "rows", "view", ...}
    # (services/chat_service.py, make_assistant_content): tách ra
    #   content = câu chữ, answer = phần còn lại để frontend vẽ lại card / bảng như lúc hỏi.
    # Tin nhắn cũ chỉ có chữ thì giữ nguyên, answer = None.
    # Tin nhắn lưu trước khi có view / follow_up... thì dùng giá trị mặc định (dict.get)
    message = dict(row)
    message["answer"] = None
    content = message["content"] or ""
    if message["role"] == "assistant" and content.startswith("{"):
        try:
            data = json.loads(content)
            message["content"] = data["message"]
            message["answer"] = {
                "type": data["type"],
                "sql": data["sql"],
                "rows": data["rows"],
                "view": data.get("view", "table"),
                "title_column": data.get("title_column", ""),
                "image_column": data.get("image_column", ""),
                "follow_up": data.get("follow_up", ""),
                "suggestions": data.get("suggestions", []),
            }
        except (ValueError, KeyError):
            pass
    return message


# --------------------------------------------------------------------------------------------
# Quota token (bảng ai_plans, organizer_ai_subscriptions, ai_usage)
# --------------------------------------------------------------------------------------------


def get_token_limit(organizer_id):
    # Số token mỗi tháng: có gói còn hạn thì lấy theo gói lớn nhất,
    # không có thì dùng mức miễn phí
    sql = f"""
    SELECT p.monthly_token_limit
    FROM organizer_ai_subscriptions s
    JOIN ai_plans p ON p.id = s.ai_plans_id
    WHERE s.organizer_id = %(organizer_id)s
      AND s.status = 'ACTIVE'
      AND s.end_time > {NOW_UTC}
    ORDER BY p.monthly_token_limit DESC
    LIMIT 1
    """
    row_list = run_query(sql, {"organizer_id": organizer_id})
    if len(row_list) == 0:
        return FREE_MONTHLY_TOKENS
    return row_list[0]["monthly_token_limit"]


def get_tokens_used_this_month(organizer_id):
    # Tổng token đã dùng từ đầu tháng
    sql = f"""
    SELECT COALESCE(SUM(input_tokens + output_tokens), 0) AS used
    FROM ai_usage
    WHERE users_id = %(organizer_id)s
      AND created_at >= date_trunc('month', {NOW_UTC})
    """
    return int(run_query(sql, {"organizer_id": organizer_id})[0]["used"])


def add_usage(organizer_id, conversation_id, input_tokens, output_tokens):
    # Ghi số token của 1 lần gọi LLM
    sql = f"""
    INSERT INTO ai_usage (users_id, ai_conversations_id, input_tokens, output_tokens,
                          created_at)
    VALUES (%(organizer_id)s, %(conversation_id)s, %(input_tokens)s, %(output_tokens)s,
            {NOW_UTC})
    RETURNING id
    """
    params = {
        "organizer_id": organizer_id,
        "conversation_id": conversation_id,
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
    }
    return run_insert(sql, params)


# --------------------------------------------------------------------------------------------
# Log câu hỏi (bảng ai_query_logs): để xem lại câu nào AI làm sai, cải thiện prompt
# --------------------------------------------------------------------------------------------


def save_query_log(
    organizer_id, conversation_id, question, answer, status, row_count, error_text, model_name
):
    # status: OK / BLOCKED (bị chặn trước khi chạy) / SQL_ERROR (DB báo lỗi) / CLARIFY / REFUSE
    sql = f"""
    INSERT INTO ai_query_logs (users_id, ai_conversations_id, question, answer_type,
                               sql_text, status, row_count, error_text, model_name, created_at)
    VALUES (%(organizer_id)s, %(conversation_id)s, %(question)s, %(answer_type)s,
            %(sql_text)s, %(status)s, %(row_count)s, %(error_text)s, %(model_name)s,
            {NOW_UTC})
    RETURNING id
    """
    params = {
        "organizer_id": organizer_id,
        "conversation_id": conversation_id,
        "question": question,
        "answer_type": answer["type"],
        "sql_text": answer["sql"],
        "status": status,
        "row_count": row_count,
        "error_text": error_text,
        "model_name": model_name,
    }
    return run_insert(sql, params)
