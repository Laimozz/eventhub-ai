# Nghiệp vụ chatbot AI cho nhà tổ chức. Ghép thành luồng trả lời 1 câu hỏi:
#   - tầng SQL: repositories/chat_repository.py
#   - kiểm tra SQL của AI: ai/sql_guard.py
#   - gọi LLM: ai/llm_client.py
# Controller ở routers/chat_router.py chỉ gọi các hàm ở đây.

# thư viện chuẩn Python: decimal - nhận ra số kiểu Decimal trong kết quả SQL
from decimal import Decimal

# từ file: config.py - số tin nhắn gửi kèm, độ dài tên cuộc trò chuyện, số tin mỗi trang
from config import LLM_HISTORY_COUNT, CHAT_TITLE_LENGTH, CHAT_PAGE_SIZE

# từ file: repositories/chat_repository.py - tầng SQL của chatbot
from repositories.chat_repository import (
    run_llm_sql,
    create_conversation,
    is_conversation_owner,
    get_conversations,
    save_message,
    get_messages_before,
    get_token_limit,
    get_tokens_used_this_month,
    add_usage,
    save_query_log,
)

# từ file: ai/sql_guard.py - chỉ cho phép 1 câu SELECT
from ai.sql_guard import check_sql_is_select

# từ file: ai/llm_client.py - hỏi LLM để đổi câu hỏi thành SQL
from ai.llm_client import ask_llm_for_sql


def get_remaining_tokens(organizer_id):
    # Số token còn lại trong tháng. Hết (<= 0) thì không cho hỏi tiếp, gợi ý mua gói
    return get_token_limit(organizer_id) - get_tokens_used_this_month(organizer_id)


def make_result(conversation_id, answer_type, message, sql, row_list):
    # Dạng dữ liệu trả về cho frontend (qua backend)
    return {
        "conversation_id": conversation_id,
        "type": answer_type,
        "message": message,
        "sql": sql,
        "rows": row_list,
    }


def clean_sql(sql):
    # Bỏ khoảng trắng và dấu chấm phẩy thừa ở cuối câu SQL của AI
    sql = sql.strip()
    while sql.endswith(";"):
        sql = sql[:-1].strip()
    return sql


def convert_rows_to_json_values(row_list):
    # Đổi số kiểu Decimal (tiền, phần trăm của PostgreSQL) thành float,
    # để JSON trả về là số (395500000.0) chứ không phải chuỗi ("395500000.00")
    result_list = []
    for row in row_list:
        new_row = {}
        for column_name in row:
            value = row[column_name]
            if isinstance(value, Decimal):
                value = float(value)
            new_row[column_name] = value
        result_list.append(new_row)
    return result_list


def run_answer_sql(answer, organizer_id):
    # Kiểm tra rồi chạy câu SQL của AI. Trả về {"status", "rows", "error_text", "message"}
    error_text = check_sql_is_select(answer["sql"])
    if error_text != "":
        return {
            "status": "BLOCKED",
            "rows": [],
            "error_text": error_text,
            "message": "Mình không thực hiện được câu hỏi này.",
        }
    try:
        row_list = run_llm_sql(answer["sql"], organizer_id)
    except Exception as error:
        # SQL sai tên cột, chạy quá giờ, bảng không được phép...:
        # không báo lỗi kỹ thuật cho người dùng, chỉ ghi log
        return {
            "status": "SQL_ERROR",
            "rows": [],
            "error_text": str(error),
            "message": "Mình chưa lấy được dữ liệu, bạn thử hỏi cách khác nhé.",
        }
    return {
        "status": "OK",
        "rows": convert_rows_to_json_values(row_list),
        "error_text": "",
        "message": answer["message"],
    }


def answer_question(organizer_id, conversation_id, question, model_name):
    # Luồng 1 câu hỏi: kiểm tra quota -> hỏi LLM -> kiểm tra SQL -> chạy SQL -> lưu tin nhắn và log

    # --- Bước 1: còn token không ---
    if get_remaining_tokens(organizer_id) <= 0:
        return make_result(
            conversation_id,
            "quota_exceeded",
            "Bạn đã dùng hết lượt chat AI tháng này. Hãy mua thêm gói để tiếp tục.",
            "",
            [],
        )

    # --- Bước 2: chưa có cuộc trò chuyện thì tạo mới, có rồi thì phải đúng chủ ---
    if conversation_id <= 0:
        conversation_id = create_conversation(organizer_id, question[:CHAT_TITLE_LENGTH])
    elif is_conversation_owner(conversation_id, organizer_id) == False:
        return make_result(conversation_id, "not_found", "Không tìm thấy cuộc trò chuyện.", "", [])

    # --- Bước 3: hỏi LLM, ghi số token ---
    # Lấy lịch sử TRƯỚC khi lưu câu hỏi mới, để câu hỏi không bị gửi trùng
    history_list = get_messages_before(conversation_id, 0, LLM_HISTORY_COUNT)
    save_message(conversation_id, "user", question)
    llm_result = ask_llm_for_sql(question, history_list, model_name)
    add_usage(
        organizer_id, conversation_id, llm_result["input_tokens"], llm_result["output_tokens"]
    )
    answer = llm_result["answer"]
    answer["sql"] = clean_sql(answer["sql"])

    # --- Bước 4: chỉ type = sql mới chạy SQL ---
    status = answer["type"].upper()  # CLARIFY / REFUSE
    row_list = []
    error_text = ""
    message = answer["message"]
    if answer["type"] == "clarify":
        message = answer["clarify_question"]
    if answer["type"] == "sql":
        run_result = run_answer_sql(answer, organizer_id)
        status = run_result["status"]
        row_list = run_result["rows"]
        error_text = run_result["error_text"]
        message = run_result["message"]

    # --- Bước 5: ghi log, lưu câu trả lời vào lịch sử chat ---
    save_query_log(
        organizer_id,
        conversation_id,
        question,
        answer,
        status,
        len(row_list),
        error_text,
        model_name,
    )
    save_message(conversation_id, "assistant", message)
    return make_result(conversation_id, answer["type"], message, answer["sql"], row_list)


def get_chat_messages(organizer_id, conversation_id, before_id):
    # Tin nhắn để hiện lên màn hình (cuộn lên thì truyền before_id = id tin cũ nhất đang hiện).
    # Trả về None nếu cuộc trò chuyện không phải của nhà tổ chức này
    if is_conversation_owner(conversation_id, organizer_id) == False:
        return None
    message_list = get_messages_before(conversation_id, before_id, CHAT_PAGE_SIZE)
    # Lấy đủ 1 trang thì có thể vẫn còn tin cũ hơn
    has_more = len(message_list) == CHAT_PAGE_SIZE
    return {"conversation_id": conversation_id, "message_list": message_list, "has_more": has_more}


def get_chat_conversations(organizer_id):
    # Danh sách cuộc trò chuyện của nhà tổ chức
    return get_conversations(organizer_id, CHAT_PAGE_SIZE)
