# OrganizerChatRepository: tầng SQL của chatbot AI cho nhà tổ chức.
#   get_token_quota      -> ChatQuota (DTO, tính từ ai_plans, organizer_ai_subscriptions, ai_usage)
#   create_conversation  -> AiConversation (bảng ai_conversations)
#   get_conversation     -> AiConversation, không phải của mình thì None
#   get_conversations    -> list AiConversation
#   get_recent_messages  -> list AiMessage (bảng ai_messages)
#   run_llm_sql          -> bảng kết quả câu SQL của AI (chạy bằng tài khoản ai_readonly)
#   save_answer          -> lưu câu hỏi, câu trả lời, số token, nhật ký câu hỏi
# Bảng ai_conversations / ai_messages dùng chung với chatbot của backend:
# chỉ đọc / ghi dòng owner_role = 'ORGANIZER', source = 'AI_SERVICE' (cột users_id = id nhà tổ chức).

# thư viện: psycopg2 - kết nối PostgreSQL; RealDictCursor trả mỗi dòng dạng dict
import psycopg2
from psycopg2.extras import RealDictCursor

# thư viện chuẩn Python: json, decimal, datetime - lưu câu trả lời dạng JSON
import json
from decimal import Decimal
from datetime import date, datetime

# từ file: config.py - tài khoản DB chỉ đọc
from config import AI_READONLY_DB_CONFIG

# từ file: repositories/base_db.py - hàm chạy SQL dùng chung (tài khoản backend), giờ UTC
from repositories.base_db import run_query, run_update, run_insert, run_insert_row, NOW_UTC

# từ file: models/chat_model.py - bảng ai_conversations, ai_messages
from models.chat_model import AiConversation, AiMessage

# từ file: dto/chat_dto.py - hạn mức token, câu trả lời Gemini, câu trả lời gửi frontend
from dto.chat_dto import ChatQuota, SqlAnswer, ChatResponse

# ====== Hằng số chỉ dùng trong file này ======
LLM_SQL_TIMEOUT_MS = 3000  # câu SQL của AI chạy quá 3 giây thì DB tự hủy
LLM_SQL_MAX_ROWS = 200  # chỉ lấy tối đa 200 dòng kết quả
FREE_MONTHLY_TOKENS = 200000  # nhà tổ chức chưa mua gói thì mỗi tháng được 200 nghìn token

# Ghi chú: f-string chỉ dùng để chèn hằng số NOW_UTC và đoạn điều kiện cố định viết trong code.
# Giá trị do người dùng gửi lên luôn truyền qua tham số %(...)s, không bao giờ ghép vào chuỗi.


def get_token_quota(organizer_id: int) -> ChatQuota:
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
    row: dict = run_query(sql, {"organizer_id": organizer_id, "free_tokens": FREE_MONTHLY_TOKENS})[0]
    token_limit: int = int(row["token_limit"])
    used_tokens: int = int(row["used_tokens"])
    return ChatQuota(
        organizer_id=organizer_id,
        token_limit=token_limit,
        used_tokens=used_tokens,
        remaining_tokens=token_limit - used_tokens,
    )


def create_conversation(organizer_id: int, title: str) -> AiConversation:
    # Tạo 1 cuộc trò chuyện mới. Trả về: AiConversation
    sql = f"""
    INSERT INTO ai_conversations (users_id, owner_role, source, title, created_at, updated_at)
    VALUES (%(organizer_id)s, 'ORGANIZER', 'AI_SERVICE', %(title)s, {NOW_UTC}, {NOW_UTC})
    RETURNING id, title, created_at, updated_at
    """
    row: dict = run_insert_row(sql, {"organizer_id": organizer_id, "title": title})
    return AiConversation(
        id=row["id"], title=row["title"], created_at=row["created_at"], updated_at=row["updated_at"]
    )


def get_conversation(conversation_id: int, organizer_id: int) -> AiConversation | None:
    # 1 cuộc trò chuyện của nhà tổ chức này (chặn đọc chat của người khác).
    # Trả về: AiConversation, không có / không phải của mình thì None
    sql = """
    SELECT id, title, created_at, updated_at FROM ai_conversations
    WHERE id = %(conversation_id)s AND users_id = %(organizer_id)s
      AND owner_role = 'ORGANIZER' AND source = 'AI_SERVICE'
    """
    row_list: list[dict] = run_query(
        sql, {"conversation_id": conversation_id, "organizer_id": organizer_id}
    )
    if len(row_list) == 0:
        return None
    row: dict = row_list[0]
    return AiConversation(
        id=row["id"], title=row["title"], created_at=row["created_at"], updated_at=row["updated_at"]
    )


def get_conversations(organizer_id: int, limit: int) -> list[AiConversation]:
    # Các cuộc trò chuyện của nhà tổ chức, cái mới nói chuyện xếp trên. Trả về: list AiConversation
    sql = """
    SELECT id, title, created_at, updated_at
    FROM ai_conversations
    WHERE users_id = %(organizer_id)s AND owner_role = 'ORGANIZER' AND source = 'AI_SERVICE'
    ORDER BY updated_at DESC, id DESC
    LIMIT %(limit)s
    """
    conversation_list: list[AiConversation] = []
    row: dict
    for row in run_query(sql, {"organizer_id": organizer_id, "limit": limit}):
        conversation: AiConversation = AiConversation(
            id=row["id"], title=row["title"], created_at=row["created_at"], updated_at=row["updated_at"]
        )
        conversation_list.append(conversation)
    return conversation_list


def get_recent_messages(conversation_id: int, before_id: int, limit: int) -> list[AiMessage]:
    # `limit` tin nhắn ngay trước tin nhắn before_id (before_id = 0: các tin nhắn mới nhất).
    # Xếp cũ -> mới như màn hình chat. Trả về: list AiMessage
    before_condition: str = ""
    if before_id > 0:
        before_condition = "AND id < %(before_id)s"
    sql = f"""
    SELECT id, role, content, created_at
    FROM ai_messages
    WHERE ai_conversations_id = %(conversation_id)s {before_condition}
    ORDER BY id DESC
    LIMIT %(limit)s
    """
    params: dict = {"conversation_id": conversation_id, "before_id": before_id, "limit": limit}
    message_list: list[AiMessage] = []
    row: dict
    for row in run_query(sql, params):
        content: str = row["content"]
        if content is None:
            content = ""
        message: AiMessage = AiMessage(
            id=row["id"], role=row["role"], content=content, created_at=row["created_at"]
        )
        message_list.append(message)
    # Lấy mới -> cũ cho nhanh, rồi đảo lại thành cũ -> mới
    message_list.reverse()
    return message_list


def save_message(conversation_id: int, role: str, content: str) -> AiMessage:
    # Lưu 1 tin nhắn, cập nhật giờ nói chuyện gần nhất của cuộc trò chuyện. Trả về: AiMessage
    sql = f"""
    INSERT INTO ai_messages (ai_conversations_id, role, content, created_at)
    VALUES (%(conversation_id)s, %(role)s, %(content)s, {NOW_UTC})
    RETURNING id, role, content, created_at
    """
    row: dict = run_insert_row(
        sql, {"conversation_id": conversation_id, "role": role, "content": content}
    )
    update_sql: str = f"UPDATE ai_conversations SET updated_at = {NOW_UTC} WHERE id = %(conversation_id)s"
    run_update(update_sql, {"conversation_id": conversation_id})
    return AiMessage(id=row["id"], role=row["role"], content=row["content"], created_at=row["created_at"])


def run_llm_sql(sql: str, organizer_id: int) -> list[dict]:
    # Chạy câu SQL do AI viết, bằng tài khoản ai_readonly (KHÔNG dùng tài khoản postgres).
    # DB tự lọc dữ liệu theo organizer_id nhờ Row Level Security (sql/chat_setup.sql),
    # nên câu SQL có viết gì cũng không thấy được dữ liệu của nhà tổ chức khác.
    # Trả về: bảng kết quả (list dòng, mỗi dòng {tên cột: giá trị}). DB báo lỗi thì báo lỗi lên trên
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
            db_row_list: list[dict] = cursor.fetchall()
    finally:
        # Luôn hủy giao dịch rồi đóng kết nối: không có gì được ghi lại
        connection.rollback()
        connection.close()

    # Số kiểu Decimal (tiền, phần trăm) đổi thành float để JSON trả về là số
    row_list: list[dict] = []
    db_row: dict
    for db_row in db_row_list:
        row: dict = {}
        column_name: str
        for column_name in db_row:
            value: object = db_row[column_name]
            if isinstance(value, Decimal):
                value = float(value)
            row[column_name] = value
        row_list.append(row)
    return row_list


def add_usage(organizer_id: int, conversation_id: int, input_tokens: int, output_tokens: int) -> int:
    # Ghi số token của 1 lần gọi LLM vào bảng ai_usage (trợ lý hỏi đáp cũng dùng hàm này)
    sql = f"""
    INSERT INTO ai_usage (users_id, ai_conversations_id, input_tokens, output_tokens, created_at)
    VALUES (%(organizer_id)s, %(conversation_id)s, %(input_tokens)s, %(output_tokens)s, {NOW_UTC})
    RETURNING id
    """
    params: dict = {
        "organizer_id": organizer_id,
        "conversation_id": conversation_id,
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
    }
    return run_insert(sql, params)


def to_json_value(value: object) -> str:
    # json.dumps không tự đổi được ngày giờ của DB: đổi thành chuỗi ISO giống FastAPI
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    return str(value)


def save_answer(
    organizer_id: int,
    question: str,
    model_name: str,
    sql_answer: SqlAnswer,
    query_status: str,
    error_text: str,
    chat_response: ChatResponse,
) -> None:
    # Lưu kết quả 1 câu hỏi (POST /chat): câu hỏi, câu trả lời, số token, nhật ký câu hỏi
    conversation_id: int = chat_response.conversation_id

    # --- Bước 1: câu hỏi và câu trả lời vào bảng ai_messages. Câu trả lời lưu dạng JSON
    #     (câu chữ, SQL, bảng kết quả, cách hiện) để mở lại vẫn thấy như lúc hỏi ---
    save_message(conversation_id, "user", question)
    answer_data: dict = chat_response.model_dump(exclude={"conversation_id"})
    answer_text: str = json.dumps(answer_data, ensure_ascii=False, default=to_json_value)
    save_message(conversation_id, "assistant", answer_text)

    # --- Bước 2: số token Gemini đã dùng (trừ vào hạn mức tháng) ---
    add_usage(organizer_id, conversation_id, sql_answer.input_tokens, sql_answer.output_tokens)

    # --- Bước 3: nhật ký câu hỏi (bảng ai_query_logs), để xem lại câu nào AI làm sai ---
    log_sql: str = f"""
    INSERT INTO ai_query_logs (users_id, ai_conversations_id, question, answer_type,
                               sql_text, status, row_count, error_text, model_name, created_at)
    VALUES (%(organizer_id)s, %(conversation_id)s, %(question)s, %(answer_type)s,
            %(sql_text)s, %(status)s, %(row_count)s, %(error_text)s, %(model_name)s, {NOW_UTC})
    """
    log_params: dict = {
        "organizer_id": organizer_id,
        "conversation_id": conversation_id,
        "question": question,
        "answer_type": sql_answer.type,
        "sql_text": sql_answer.sql,
        "status": query_status,
        "row_count": len(chat_response.rows),
        "error_text": error_text,
        "model_name": model_name,
    }
    run_update(log_sql, log_params)
