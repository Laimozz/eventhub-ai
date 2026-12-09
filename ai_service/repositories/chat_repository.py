# OrganizerChatRepository: tầng SQL của chatbot AI cho nhà tổ chức.
# Mỗi hàm đọc / ghi DB rồi đóng gói kết quả thành 1 lớp thực thể (models/chat_model.py):
#   get_token_quota -> ChatQuota, create_conversation / get_conversation -> ConversationItem,
#   get_messages_before -> list MessageItem, run_llm_sql -> SqlResult, save_answer -> MessageItem
# Nghiệp vụ ở services/chat_service.py, controller ở routers/chat_router.py.

# thư viện: psycopg2 - kết nối PostgreSQL
import psycopg2

# thư viện chuẩn Python: json, decimal, datetime - đọc/ghi câu trả lời dạng JSON (kèm SQL, bảng kết quả)
import json
from decimal import Decimal
from datetime import date, datetime

# thư viện: psycopg2 - RealDictCursor trả mỗi dòng dạng dict (lấy giá trị bằng tên cột)
from psycopg2.extras import RealDictCursor

# từ file: config.py - tài khoản DB chỉ đọc
from config import AI_READONLY_DB_CONFIG

# từ file: repositories/base_db.py - hàm chạy SQL dùng chung (tài khoản backend), giờ UTC
from repositories.base_db import run_query, run_update, run_insert, run_insert_row, NOW_UTC

# từ file: ai/sql_guard.py - chỉ cho phép 1 câu SELECT
from ai.sql_guard import check_sql_is_select

# từ file: models/chat_model.py - các lớp thực thể của chatbot
from models.chat_model import (
    ChatQuota,
    ConversationItem,
    MessageItem,
    SavedAnswer,
    SqlResult,
)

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
    # Trả về: SqlResult (trạng thái OK / BLOCKED / SQL_ERROR, bảng kết quả, lý do lỗi)

    # --- Bước 1: kiểm tra chỉ là 1 câu SELECT (chặn sớm, báo lỗi dễ hiểu) ---
    error_text = check_sql_is_select(sql)
    if error_text != "":
        return SqlResult(status="BLOCKED", rows=[], error_text=error_text)

    # --- Bước 2: chạy trong giao dịch chỉ đọc, có giới hạn thời gian và số dòng ---
    connection = psycopg2.connect(cursor_factory=RealDictCursor, **AI_READONLY_DB_CONFIG)
    try:
        with connection.cursor() as cursor:
            # Giao dịch chỉ đọc: có lọt câu UPDATE/DELETE thì DB cũng từ chối
            cursor.execute("SET TRANSACTION READ ONLY")
            # Câu chạy quá LLM_SQL_TIMEOUT_MS mili giây thì DB tự hủy (chống câu SQL nặng)
            cursor.execute("SET LOCAL statement_timeout = %s", (int(LLM_SQL_TIMEOUT_MS),))
            # Báo cho RLS biết nhà tổ chức nào đang hỏi (chỉ có hiệu lực trong giao dịch này)
            cursor.execute("SET LOCAL app.organizer_id = %s", (str(int(organizer_id)),))
            # Bọc câu của AI vào trong 1 subquery: chen câu thứ 2 thì lỗi cú pháp, câu ghi giấu
            # trong WITH thì PostgreSQL không cho. Không truyền tham số: dấu % (LIKE '%abc%') giữ nguyên
            cursor.execute(
                "SELECT * FROM (\n" + sql + "\n) AS llm_result LIMIT " + str(int(LLM_SQL_MAX_ROWS))
            )
            row_list = cursor.fetchall()
    except Exception as error:
        # SQL sai tên cột, chạy quá giờ, bảng không được phép...: chỉ ghi lại lỗi
        return SqlResult(status="SQL_ERROR", rows=[], error_text=str(error))
    finally:
        # Luôn hủy giao dịch rồi đóng kết nối: không có gì được ghi lại
        connection.rollback()
        connection.close()

    # --- Bước 3: số kiểu Decimal (tiền, phần trăm) đổi thành float để JSON trả về là số ---
    clean_row_list = []
    for row in row_list:
        clean_row = {}
        for column_name in row:
            value = row[column_name]
            if isinstance(value, Decimal):
                value = float(value)
            clean_row[column_name] = value
        clean_row_list.append(clean_row)
    return SqlResult(status="OK", rows=clean_row_list, error_text="")


# --------------------------------------------------------------------------------------------
# Cuộc trò chuyện và tin nhắn
# (bảng ai_conversations, ai_messages; cột users_id = id nhà tổ chức)
# Bảng dùng chung với chatbot của backend: chỉ đọc/ghi dòng owner_role = 'ORGANIZER', source = 'AI_SERVICE'
# --------------------------------------------------------------------------------------------


def create_conversation(organizer_id, title):
    # Tạo 1 cuộc trò chuyện mới. Trả về: ConversationItem
    sql = f"""
    INSERT INTO ai_conversations (users_id, owner_role, source, title, created_at, updated_at)
    VALUES (%(organizer_id)s, 'ORGANIZER', 'AI_SERVICE', %(title)s, {NOW_UTC}, {NOW_UTC})
    RETURNING id, title, created_at, updated_at
    """
    row = run_insert_row(sql, {"organizer_id": organizer_id, "title": title})
    return ConversationItem(
        id=row["id"], title=row["title"], created_at=row["created_at"], updated_at=row["updated_at"]
    )


def get_conversation(conversation_id, organizer_id):
    # 1 cuộc trò chuyện của nhà tổ chức này (chặn đọc chat của người khác).
    # Trả về: ConversationItem, không có / không phải của mình thì None
    sql = """
    SELECT id, title, created_at, updated_at FROM ai_conversations
    WHERE id = %(conversation_id)s AND users_id = %(organizer_id)s
      AND owner_role = 'ORGANIZER' AND source = 'AI_SERVICE'
    """
    params = {"conversation_id": conversation_id, "organizer_id": organizer_id}
    row_list = run_query(sql, params)
    if len(row_list) == 0:
        return None
    row = row_list[0]
    return ConversationItem(
        id=row["id"], title=row["title"], created_at=row["created_at"], updated_at=row["updated_at"]
    )


def get_conversations(organizer_id, limit):
    # Danh sách cuộc trò chuyện của nhà tổ chức, cái mới nói chuyện xếp trên.
    # Trả về: list ConversationItem
    sql = """
    SELECT id, title, created_at, updated_at
    FROM ai_conversations
    WHERE users_id = %(organizer_id)s AND owner_role = 'ORGANIZER' AND source = 'AI_SERVICE'
    ORDER BY updated_at DESC, id DESC
    LIMIT %(limit)s
    """
    conversation_list = []
    for row in run_query(sql, {"organizer_id": organizer_id, "limit": limit}):
        conversation = ConversationItem(
            id=row["id"], title=row["title"], created_at=row["created_at"], updated_at=row["updated_at"]
        )
        conversation_list.append(conversation)
    return conversation_list


def save_message(conversation_id, role, content):
    # Lưu 1 tin nhắn (role = "user" hoặc "assistant"), cập nhật giờ sửa của cuộc trò chuyện.
    # Trả về: MessageItem
    sql = f"""
    INSERT INTO ai_messages (ai_conversations_id, role, content, created_at)
    VALUES (%(conversation_id)s, %(role)s, %(content)s, {NOW_UTC})
    RETURNING id, role, content, created_at
    """
    params = {"conversation_id": conversation_id, "role": role, "content": content}
    row = run_insert_row(sql, params)
    update_sql = f"""
    UPDATE ai_conversations SET updated_at = {NOW_UTC}
    WHERE id = %(conversation_id)s
    """
    run_update(update_sql, {"conversation_id": conversation_id})
    return MessageItem(
        id=row["id"], role=row["role"], content=row["content"], created_at=row["created_at"]
    )


def get_messages_before(conversation_id, before_id, limit):
    # Lấy `limit` tin nhắn ngay trước tin nhắn before_id (phân trang khi cuộn lên).
    # before_id = 0: lấy các tin nhắn mới nhất. Xếp cũ -> mới như màn hình chat.
    # Trả về: list MessageItem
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
    # lấy mới -> cũ cho nhanh, rồi đảo lại thành cũ -> mới
    row_list.reverse()

    # Mỗi dòng đóng gói thành 1 MessageItem. Câu trả lời của AI được lưu dạng JSON
    # (xem save_answer): tách ra content = câu chữ, answer = SQL, bảng kết quả, cách hiện.
    # Tin nhắn chỉ có chữ thì answer = None
    message_list = []
    for row in row_list:
        content = row["content"]
        if content is None:
            content = ""
        answer = None
        if row["role"] == "assistant" and content.startswith("{"):
            try:
                saved_data = json.loads(content)
                content = saved_data["message"]
                answer = SavedAnswer(
                    type=saved_data["type"],
                    sql=saved_data["sql"],
                    rows=saved_data["rows"],
                    view=saved_data.get("view", "table"),
                    title_column=saved_data.get("title_column", ""),
                    image_column=saved_data.get("image_column", ""),
                    follow_up=saved_data.get("follow_up", ""),
                    suggestions=saved_data.get("suggestions", []),
                )
            except (ValueError, KeyError):
                pass
        message_list.append(
            MessageItem(
                id=row["id"], role=row["role"], content=content,
                created_at=row["created_at"], answer=answer,
            )
        )
    return message_list


# --------------------------------------------------------------------------------------------
# Quota token (bảng ai_plans, organizer_ai_subscriptions, ai_usage)
# --------------------------------------------------------------------------------------------


def get_token_quota(organizer_id):
    # Hạn mức token tháng này: có gói còn hạn thì lấy theo gói lớn nhất, không có thì mức miễn phí,
    # trừ đi số token đã dùng từ đầu tháng. Trả về: ChatQuota
    sql = f"""
    SELECT
        COALESCE((
            SELECT MAX(p.monthly_token_limit)
            FROM organizer_ai_subscriptions s
            JOIN ai_plans p ON p.id = s.ai_plans_id
            WHERE s.organizer_id = %(organizer_id)s
              AND s.status = 'ACTIVE'
              AND s.end_time > {NOW_UTC}
        ), %(free_tokens)s) AS token_limit,
        (
            SELECT COALESCE(SUM(input_tokens + output_tokens), 0)
            FROM ai_usage
            WHERE users_id = %(organizer_id)s
              AND created_at >= date_trunc('month', {NOW_UTC})
        ) AS used_tokens
    """
    row = run_query(sql, {"organizer_id": organizer_id, "free_tokens": FREE_MONTHLY_TOKENS})[0]
    token_limit = int(row["token_limit"])
    used_tokens = int(row["used_tokens"])
    return ChatQuota(
        organizer_id=organizer_id,
        token_limit=token_limit,
        used_tokens=used_tokens,
        remaining_tokens=token_limit - used_tokens,
    )


def add_usage(organizer_id, conversation_id, input_tokens, output_tokens):
    # Ghi số token của 1 lần gọi LLM (trợ lý hỏi đáp cũng dùng hàm này)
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
# Lưu kết quả 1 câu hỏi: số token, nhật ký câu hỏi, câu trả lời
# --------------------------------------------------------------------------------------------


def to_json_value(value):
    # json.dumps không tự đổi được ngày giờ của DB: đổi thành chuỗi ISO giống FastAPI
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    return str(value)


def save_answer(organizer_id, question, sql_answer, sql_result, chat_response, model_name):
    # Lưu kết quả 1 câu hỏi của nhà tổ chức (POST /chat): câu hỏi, câu trả lời, số token, nhật ký.
    # Trả về: MessageItem (câu trả lời đã lưu)
    conversation_id = chat_response.conversation_id

    # --- Bước 1: câu hỏi của nhà tổ chức vào lịch sử chat ---
    save_message(conversation_id, "user", question)

    # --- Bước 2: số token Gemini đã dùng (trừ vào hạn mức tháng) ---
    add_usage(organizer_id, conversation_id, sql_answer.input_tokens, sql_answer.output_tokens)

    # --- Bước 3: nhật ký câu hỏi (ai_query_logs), để xem lại câu nào AI làm sai ---
    log_sql = f"""
    INSERT INTO ai_query_logs (users_id, ai_conversations_id, question, answer_type,
                               sql_text, status, row_count, error_text, model_name, created_at)
    VALUES (%(organizer_id)s, %(conversation_id)s, %(question)s, %(answer_type)s,
            %(sql_text)s, %(status)s, %(row_count)s, %(error_text)s, %(model_name)s,
            {NOW_UTC})
    """
    run_update(
        log_sql,
        {
            "organizer_id": organizer_id,
            "conversation_id": conversation_id,
            "question": question,
            "answer_type": sql_answer.type,
            "sql_text": sql_answer.sql,
            "status": sql_result.status,
            "row_count": len(sql_result.rows),
            "error_text": sql_result.error_text,
            "model_name": model_name,
        },
    )

    # --- Bước 4: câu trả lời vào lịch sử chat dạng JSON (câu chữ, SQL, bảng kết quả, cách hiện),
    #     để mở lại cuộc trò chuyện vẫn thấy như lúc hỏi (không chạy lại SQL) ---
    saved_content = chat_response.model_dump(exclude={"conversation_id"})
    content_text = json.dumps(saved_content, ensure_ascii=False, default=to_json_value)
    return save_message(conversation_id, "assistant", content_text)
