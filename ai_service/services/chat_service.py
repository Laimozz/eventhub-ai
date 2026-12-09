# Nghiệp vụ chatbot AI cho nhà tổ chức. Ghép thành luồng trả lời 1 câu hỏi:
#   - tầng SQL: repositories/chat_repository.py
#   - kiểm tra SQL của AI: ai/sql_guard.py
#   - gọi LLM: ai/llm_client.py
# Controller ở routers/chat_router.py chỉ gọi các hàm ở đây.

# từ file: config.py - độ dài tên cuộc trò chuyện
from config import CHAT_TITLE_LENGTH

# từ file: repositories/chat_repository.py - tầng SQL của chatbot (mỗi hàm trả về 1 lớp thực thể)
from repositories.chat_repository import (
    get_token_quota,
    create_conversation,
    get_conversation,
    get_conversations,
    get_messages_before,
    save_message,
    run_llm_sql,
    save_answer,
)

# từ file: ai/llm_client.py - hỏi Gemini để đổi câu hỏi thành SQL
from ai.llm_client import ask_llm_for_sql

# từ file: schemas/chat_schema.py - câu trả lời trả về cho frontend, kết quả chạy SQL
from schemas.chat_schema import ChatResponse, SqlResult

# ====== Hằng số chỉ dùng trong file này ======
CHAT_PAGE_SIZE = 20  # mỗi lần cuộn lên lấy 20 tin nhắn
LLM_HISTORY_COUNT = 6  # gửi kèm 6 tin nhắn gần nhất để LLM hiểu ngữ cảnh
MAX_SUGGESTIONS = 3  # tối đa 3 nút gợi ý
MAX_SUGGESTION_LENGTH = 80  # nút gợi ý dài quá thì bỏ
VIEW_LIST = ["cards", "number", "table"]
# Cách hiện khi không có kết quả (hết token, không tìm thấy cuộc trò chuyện)
NO_DISPLAY = {"view": "none", "title_column": "", "image_column": "", "follow_up": "", "suggestions": []}


def answer_question(organizer_id, conversation_id, question, model_name):
    # Luồng 1 câu hỏi của nhà tổ chức (POST /chat). Trả về ChatResponse

    # --- Bước 1: còn token trong tháng không (ChatQuota) ---
    quota = get_token_quota(organizer_id)
    if quota.remaining_tokens <= 0:
        return ChatResponse(
            conversation_id=conversation_id,
            type="quota_exceeded",
            message="Bạn đã dùng hết lượt chat AI tháng này. Hãy mua thêm gói để tiếp tục.",
            sql="",
            rows=[],
            **NO_DISPLAY,
        )

    # --- Bước 2: cuộc trò chuyện (ConversationItem): chưa có thì tạo mới, có rồi thì phải đúng chủ ---
    if conversation_id <= 0:
        conversation = create_conversation(organizer_id, question[:CHAT_TITLE_LENGTH])
    else:
        conversation = get_conversation(conversation_id, organizer_id)
    if conversation is None:
        return ChatResponse(
            conversation_id=conversation_id,
            type="not_found",
            message="Không tìm thấy cuộc trò chuyện.",
            sql="",
            rows=[],
            **NO_DISPLAY,
        )

    # --- Bước 3: vài tin nhắn gần nhất (MessageItem) làm ngữ cảnh, rồi mới lưu câu hỏi mới
    #     (lấy TRƯỚC khi lưu để câu hỏi không bị gửi trùng) ---
    history_list = []
    for old_message in get_messages_before(conversation.id, 0, LLM_HISTORY_COUNT):
        content = old_message.content
        if old_message.answer is not None:
            # Gửi kèm câu SQL đã chạy để AI hiểu câu hỏi nối tiếp ("xem thêm" = OFFSET tiếp),
            # và câu hỏi mời đi tiếp để AI hiểu "có" là trả lời câu nào
            if old_message.answer.sql != "":
                content += f" (SQL đã chạy, ra {len(old_message.answer.rows)} dòng: {old_message.answer.sql})"
            if old_message.answer.follow_up != "":
                content += " " + old_message.answer.follow_up
        history_list.append({"role": old_message.role, "content": content})
    save_message(conversation.id, "user", question)

    # --- Bước 4: hỏi Gemini để đổi câu hỏi thành SQL (SqlAnswer) ---
    sql_answer = ask_llm_for_sql(question, history_list, model_name)
    # Bỏ khoảng trắng và dấu chấm phẩy thừa ở cuối câu SQL của AI
    sql_answer.sql = sql_answer.sql.strip()
    while sql_answer.sql.endswith(";"):
        sql_answer.sql = sql_answer.sql[:-1].strip()

    # --- Bước 5: chỉ type = sql mới chạy SQL (SqlResult): kiểm tra chỉ là 1 câu SELECT rồi chạy
    #     bằng tài khoản ai_readonly (DB tự lọc theo nhà tổ chức nhờ Row Level Security) ---
    message = sql_answer.message
    if sql_answer.type == "clarify":
        message = sql_answer.clarify_question
    if sql_answer.type == "sql":
        sql_result = run_llm_sql(sql_answer.sql, organizer_id)
        if sql_result.status == "BLOCKED":
            message = "Mình không thực hiện được câu hỏi này."
        elif sql_result.status == "SQL_ERROR":
            message = "Mình chưa lấy được dữ liệu, bạn thử hỏi cách khác nhé."
    else:
        sql_result = SqlResult(status=sql_answer.type.upper(), rows=[], error_text="")

    # --- Bước 6: cách frontend hiện kết quả. AI đã chọn, ở đây kiểm tra lại:
    #     tên cột phải có thật trong kết quả, view phải hợp với kết quả ---
    row_list = sql_result.rows
    column_list = list(row_list[0].keys()) if len(row_list) > 0 else []
    title_column = sql_answer.title_column if sql_answer.title_column in column_list else ""
    image_column = sql_answer.image_column if sql_answer.image_column in column_list else ""
    view = sql_answer.view
    if sql_answer.type != "sql":
        view = "none"
    elif view not in VIEW_LIST:
        view = "table"
    elif view == "number" and len(row_list) != 1:
        view = "table"
    elif view == "cards" and title_column == "":
        view = "table"
    suggestion_list = []
    for suggestion in sql_answer.suggestions:
        if 0 < len(suggestion.strip()) <= MAX_SUGGESTION_LENGTH:
            suggestion_list.append(suggestion.strip())
    follow_up = sql_answer.follow_up.strip()
    # Chạy SQL lỗi / bị chặn thì câu mời "xem thêm" không còn đúng nữa
    if sql_answer.type == "sql" and sql_result.status != "OK":
        follow_up = ""
    chat_response = ChatResponse(
        conversation_id=conversation.id,
        type=sql_answer.type,
        message=message,
        sql=sql_answer.sql,
        rows=row_list,
        view=view,
        title_column=title_column,
        image_column=image_column,
        follow_up=follow_up,
        suggestions=suggestion_list[:MAX_SUGGESTIONS],
    )

    # --- Bước 7: lưu số token, nhật ký câu hỏi và câu trả lời (MessageItem) ---
    save_answer(organizer_id, question, sql_answer, sql_result, chat_response, model_name)
    return chat_response


def get_remaining_quota(organizer_id):
    # Hạn mức token tháng này (GET /chat/quota)
    return get_token_quota(organizer_id)


def get_chat_messages(organizer_id, conversation_id, before_id):
    # Tin nhắn để hiện lên màn hình (cuộn lên thì truyền before_id = id tin cũ nhất đang hiện).
    # Trả về None nếu cuộc trò chuyện không phải của nhà tổ chức này
    if get_conversation(conversation_id, organizer_id) is None:
        return None
    message_list = get_messages_before(conversation_id, before_id, CHAT_PAGE_SIZE)
    # Lấy đủ 1 trang thì có thể vẫn còn tin cũ hơn
    has_more = len(message_list) == CHAT_PAGE_SIZE
    return {"conversation_id": conversation_id, "message_list": message_list, "has_more": has_more}


def get_chat_conversations(organizer_id):
    # Danh sách cuộc trò chuyện của nhà tổ chức
    return get_conversations(organizer_id, CHAT_PAGE_SIZE)
