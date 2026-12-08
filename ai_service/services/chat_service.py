# Nghiệp vụ chatbot AI cho nhà tổ chức. Ghép thành luồng trả lời 1 câu hỏi:
#   - tầng SQL: repositories/chat_repository.py
#   - kiểm tra SQL của AI: ai/sql_guard.py
#   - gọi LLM: ai/llm_client.py
# Controller ở routers/chat_router.py chỉ gọi các hàm ở đây.

# thư viện chuẩn Python: decimal - nhận ra số kiểu Decimal trong kết quả SQL
from decimal import Decimal

# thư viện chuẩn Python: json, datetime - lưu câu trả lời kèm SQL và bảng kết quả thành chuỗi JSON
import json
from datetime import date, datetime

# từ file: config.py - độ dài tên cuộc trò chuyện
from config import CHAT_TITLE_LENGTH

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

# từ file: schemas/chat_schema.py - câu trả lời trả về cho frontend
from schemas.chat_schema import ChatResponse

# ====== Hằng số chỉ dùng trong file này ======
CHAT_PAGE_SIZE = 20  # mỗi lần cuộn lên lấy 20 tin nhắn
LLM_HISTORY_COUNT = 6  # gửi kèm 6 tin nhắn gần nhất để LLM hiểu ngữ cảnh
MAX_SUGGESTIONS = 3  # tối đa 3 nút gợi ý
MAX_SUGGESTION_LENGTH = 80  # nút gợi ý dài quá thì bỏ
VIEW_LIST = ["cards", "number", "table"]
# Cách hiện khi không có kết quả (hết token, không tìm thấy cuộc trò chuyện)
NO_DISPLAY = {"view": "none", "title_column": "", "image_column": "", "follow_up": "", "suggestions": []}


def get_remaining_tokens(organizer_id):
    # Số token còn lại trong tháng (GET /chat/quota). Hết (<= 0) thì không cho hỏi tiếp, gợi ý mua gói
    return get_token_limit(organizer_id) - get_tokens_used_this_month(organizer_id)


def to_json_value(value):
    # json.dumps không tự đổi được ngày giờ của DB: đổi thành chuỗi ISO giống FastAPI
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    return str(value)


def answer_question(organizer_id, conversation_id, question, model_name):
    # Luồng 1 câu hỏi của nhà tổ chức (POST /chat):
    # kiểm tra token -> lưu câu hỏi -> AI viết SQL -> kiểm tra SQL -> chạy SQL -> lưu log và câu trả lời
    # Trả về ChatResponse

    # --- Bước 1: còn token trong tháng không ---
    remaining_tokens = get_token_limit(organizer_id) - get_tokens_used_this_month(organizer_id)
    if remaining_tokens <= 0:
        return ChatResponse(
            conversation_id=conversation_id,
            type="quota_exceeded",
            message="Bạn đã dùng hết lượt chat AI tháng này. Hãy mua thêm gói để tiếp tục.",
            sql="",
            rows=[],
            **NO_DISPLAY,
        )

    # --- Bước 2: chưa có cuộc trò chuyện thì tạo mới, có rồi thì phải đúng chủ ---
    if conversation_id <= 0:
        conversation_id = create_conversation(organizer_id, question[:CHAT_TITLE_LENGTH])
    elif is_conversation_owner(conversation_id, organizer_id) == False:
        return ChatResponse(
            conversation_id=conversation_id,
            type="not_found",
            message="Không tìm thấy cuộc trò chuyện.",
            sql="",
            rows=[],
            **NO_DISPLAY,
        )

    # --- Bước 3: lấy vài tin nhắn gần nhất làm ngữ cảnh, rồi mới lưu câu hỏi mới
    #     (lấy TRƯỚC khi lưu để câu hỏi không bị gửi trùng) ---
    history_list = []
    for old_message in get_messages_before(conversation_id, 0, LLM_HISTORY_COUNT):
        content = old_message["content"]
        old_answer = old_message["answer"]
        if old_answer is not None:
            # Gửi kèm câu SQL đã chạy để AI hiểu câu hỏi nối tiếp ("xem thêm" = OFFSET tiếp),
            # và câu hỏi mời đi tiếp để AI hiểu "có" là trả lời câu nào
            if old_answer["sql"] != "":
                content += f" (SQL đã chạy, ra {len(old_answer['rows'])} dòng: {old_answer['sql']})"
            if old_answer["follow_up"] != "":
                content += " " + old_answer["follow_up"]
        history_list.append({"role": old_message["role"], "content": content})
    save_message(conversation_id, "user", question)

    # --- Bước 4: hỏi AI (Gemini) để đổi câu hỏi thành SQL, ghi số token đã dùng ---
    llm_result = ask_llm_for_sql(question, history_list, model_name)
    add_usage(
        organizer_id, conversation_id, llm_result["input_tokens"], llm_result["output_tokens"]
    )
    answer = llm_result["answer"]
    # Bỏ khoảng trắng và dấu chấm phẩy thừa ở cuối câu SQL của AI
    answer["sql"] = answer["sql"].strip()
    while answer["sql"].endswith(";"):
        answer["sql"] = answer["sql"][:-1].strip()

    # --- Bước 5: chỉ type = sql mới chạy SQL: kiểm tra chỉ là 1 câu SELECT, rồi chạy bằng
    #     tài khoản ai_readonly (DB tự lọc theo nhà tổ chức nhờ Row Level Security) ---
    status = answer["type"].upper()  # CLARIFY / REFUSE
    row_list = []
    error_text = ""
    message = answer["message"]
    if answer["type"] == "clarify":
        message = answer["clarify_question"]
    if answer["type"] == "sql":
        error_text = check_sql_is_select(answer["sql"])
        if error_text != "":
            status = "BLOCKED"
            message = "Mình không thực hiện được câu hỏi này."
        else:
            try:
                status = "OK"
                for row in run_llm_sql(answer["sql"], organizer_id):
                    # Số kiểu Decimal (tiền, phần trăm) đổi thành float để JSON trả về là số
                    new_row = {}
                    for column_name in row:
                        value = row[column_name]
                        if isinstance(value, Decimal):
                            value = float(value)
                        new_row[column_name] = value
                    row_list.append(new_row)
            except Exception as error:
                # SQL sai tên cột, chạy quá giờ, bảng không được phép...:
                # không báo lỗi kỹ thuật cho người dùng, chỉ ghi log
                status = "SQL_ERROR"
                row_list = []
                error_text = str(error)
                message = "Mình chưa lấy được dữ liệu, bạn thử hỏi cách khác nhé."

    # --- Bước 6: cách frontend hiện kết quả. AI đã chọn trong câu trả lời, ở đây kiểm tra lại:
    #     tên cột phải có thật trong kết quả, view phải hợp với kết quả ---
    column_list = list(row_list[0].keys()) if len(row_list) > 0 else []
    title_column = answer["title_column"] if answer["title_column"] in column_list else ""
    image_column = answer["image_column"] if answer["image_column"] in column_list else ""
    view = answer["view"]
    if answer["type"] != "sql":
        view = "none"
    elif view not in VIEW_LIST:
        view = "table"
    elif view == "number" and len(row_list) != 1:
        view = "table"
    elif view == "cards" and title_column == "":
        view = "table"
    suggestion_list = []
    for suggestion in answer["suggestions"]:
        if 0 < len(suggestion.strip()) <= MAX_SUGGESTION_LENGTH:
            suggestion_list.append(suggestion.strip())
    follow_up = answer["follow_up"].strip()
    # Chạy SQL lỗi / bị chặn thì câu mời "xem thêm" không còn đúng nữa
    if answer["type"] == "sql" and status != "OK":
        follow_up = ""
    display = {
        "view": view,
        "title_column": title_column,
        "image_column": image_column,
        "follow_up": follow_up,
        "suggestions": suggestion_list[:MAX_SUGGESTIONS],
    }

    # --- Bước 7: ghi nhật ký câu hỏi (ai_query_logs) ---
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

    # --- Bước 8: lưu câu trả lời vào lịch sử chat dạng JSON (câu chữ, SQL, bảng kết quả,
    #     cách hiện) để mở lại cuộc trò chuyện vẫn thấy như lúc hỏi (không chạy lại SQL) ---
    saved_content = {"message": message, "type": answer["type"], "sql": answer["sql"], "rows": row_list}
    saved_content.update(display)
    save_message(
        conversation_id,
        "assistant",
        json.dumps(saved_content, ensure_ascii=False, default=to_json_value),
    )
    return ChatResponse(
        conversation_id=conversation_id,
        type=answer["type"],
        message=message,
        sql=answer["sql"],
        rows=row_list,
        **display,
    )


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
