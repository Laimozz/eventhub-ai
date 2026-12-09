# OrganizerChatService: nghiệp vụ chatbot AI cho nhà tổ chức.
# Cả UC "Chat với trợ lý dữ liệu AI" nằm trong 1 hàm lớn: answer_question.
# Mỗi bước gọi 1 hàm, hàm đó trả về 1 lớp thực thể (models/chat_model.py):
#   OrganizerChatRepository.get_token_quota      -> ChatQuota          (còn bao nhiêu token)
#   OrganizerChatRepository.create_conversation  -> ConversationItem   (cuộc trò chuyện mới)
#   OrganizerChatRepository.get_messages_before  -> list MessageItem   (tin nhắn cũ làm ngữ cảnh)
#   GeminiClient.ask_llm_for_sql                 -> SqlAnswer          (Gemini viết SQL)
#   OrganizerChatRepository.run_llm_sql          -> SqlResult          (kiểm tra rồi chạy SQL)
#   OrganizerChatRepository.save_answer          -> MessageItem        (lưu câu hỏi, câu trả lời)
# Cuối cùng đóng gói thành ChatResponse (DTO, dto/chat_dto.py) trả cho frontend.

# từ file: config.py - độ dài tên cuộc trò chuyện
from config import CHAT_TITLE_LENGTH

# từ file: repositories/chat_repository.py - tầng SQL của chatbot (mỗi hàm trả về 1 lớp thực thể)
from repositories.chat_repository import (
    get_token_quota,
    create_conversation,
    get_conversation,
    get_messages_before,
    run_llm_sql,
    save_answer,
)

# từ file: ai/llm_client.py - hỏi Gemini để đổi câu hỏi thành SQL
from ai.llm_client import ask_llm_for_sql

# từ file: models/chat_model.py - kết quả chạy SQL
from models.chat_model import SqlResult

# từ file: dto/chat_dto.py - câu trả lời trả về cho frontend, 1 trang tin nhắn
from dto.chat_dto import ChatResponse, MessagePageResponse

# ====== Hằng số chỉ dùng trong file này ======
CHAT_PAGE_SIZE = 20  # mỗi lần cuộn lên lấy 20 tin nhắn
LLM_HISTORY_COUNT = 6  # gửi kèm 6 tin nhắn gần nhất để LLM hiểu ngữ cảnh
MAX_SUGGESTIONS = 3  # tối đa 3 nút gợi ý
MAX_SUGGESTION_LENGTH = 80  # nút gợi ý dài quá thì bỏ
VIEW_LIST = ["cards", "number", "table"]


def make_short_response(conversation_id, response_type, message):
    # Câu trả lời không có kết quả SQL (hết token, không tìm thấy cuộc trò chuyện)
    return ChatResponse(
        conversation_id=conversation_id,
        type=response_type,
        message=message,
        sql="",
        rows=[],
        view="none",
        title_column="",
        image_column="",
        follow_up="",
        suggestions=[],
    )


def answer_question(organizer_id, conversation_id, question, model_name):
    # Luồng 1 câu hỏi của nhà tổ chức (POST /chat).
    # Nhận: id nhà tổ chức, id cuộc trò chuyện (0 = cuộc mới), câu hỏi, tên model Gemini
    # Trả về: ChatResponse

    # --- Bước 1: còn token trong tháng không (ChatQuota) ---
    quota = get_token_quota(organizer_id)
    if quota.remaining_tokens <= 0:
        return make_short_response(
            conversation_id,
            "quota_exceeded",
            "Bạn đã dùng hết lượt chat AI tháng này. Hãy mua thêm gói để tiếp tục.",
        )

    # --- Bước 2: cuộc trò chuyện (ConversationItem): chưa có thì tạo mới,
    #     có rồi thì phải đúng là của nhà tổ chức này ---
    if conversation_id <= 0:
        conversation_title = question[:CHAT_TITLE_LENGTH]
        conversation = create_conversation(organizer_id, conversation_title)
    else:
        conversation = get_conversation(conversation_id, organizer_id)
    if conversation is None:
        return make_short_response(conversation_id, "not_found", "Không tìm thấy cuộc trò chuyện.")

    # --- Bước 3: vài tin nhắn gần nhất (MessageItem) làm ngữ cảnh cho Gemini ---
    old_message_list = get_messages_before(conversation.id, 0, LLM_HISTORY_COUNT)
    history_list = []
    for old_message in old_message_list:
        history_text = old_message.content
        if old_message.answer is not None:
            # Gửi kèm câu SQL đã chạy để AI hiểu câu hỏi nối tiếp ("xem thêm" = OFFSET tiếp)
            if old_message.answer.sql != "":
                row_count = len(old_message.answer.rows)
                history_text = (
                    history_text
                    + " (SQL đã chạy, ra " + str(row_count) + " dòng: "
                    + old_message.answer.sql + ")"
                )
            # Gửi kèm câu AI đã hỏi tiếp, để AI hiểu "có" là trả lời câu nào
            if old_message.answer.follow_up != "":
                history_text = history_text + " " + old_message.answer.follow_up
        history_list.append({"role": old_message.role, "content": history_text})

    # --- Bước 4: hỏi Gemini để đổi câu hỏi thành SQL (SqlAnswer) ---
    sql_answer = ask_llm_for_sql(question, history_list, model_name)
    # Bỏ khoảng trắng và dấu chấm phẩy thừa ở cuối câu SQL của AI
    sql_answer.sql = sql_answer.sql.strip()
    while sql_answer.sql.endswith(";"):
        sql_answer.sql = sql_answer.sql[:-1].strip()

    # --- Bước 5: chỉ khi AI trả loại "sql" mới chạy SQL (SqlResult).
    #     run_llm_sql tự kiểm tra chỉ là 1 câu SELECT rồi mới chạy bằng tài khoản ai_readonly
    #     (DB tự lọc theo nhà tổ chức nhờ Row Level Security) ---
    if sql_answer.type == "sql":
        sql_result = run_llm_sql(sql_answer.sql, organizer_id)
    else:
        sql_result = SqlResult(status=sql_answer.type.upper(), rows=[], error_text="")

    # --- Bước 6: câu nói với nhà tổ chức ---
    if sql_answer.type == "clarify":
        message = sql_answer.clarify_question
    elif sql_result.status == "BLOCKED":
        message = "Mình không thực hiện được câu hỏi này."
    elif sql_result.status == "SQL_ERROR":
        message = "Mình chưa lấy được dữ liệu, bạn thử hỏi cách khác nhé."
    else:
        message = sql_answer.message

    # --- Bước 7: cách frontend hiện kết quả. AI đã chọn, ở đây kiểm tra lại:
    #     tên cột phải có thật trong kết quả, cách hiện phải hợp với kết quả ---
    row_list = sql_result.rows
    column_name_list = []
    if len(row_list) > 0:
        for column_name in row_list[0]:
            column_name_list.append(column_name)

    title_column = ""
    if sql_answer.title_column in column_name_list:
        title_column = sql_answer.title_column

    image_column = ""
    if sql_answer.image_column in column_name_list:
        image_column = sql_answer.image_column

    if sql_answer.type != "sql":
        view = "none"
    elif sql_answer.view not in VIEW_LIST:
        view = "table"
    elif sql_answer.view == "number" and len(row_list) != 1:
        view = "table"
    elif sql_answer.view == "cards" and title_column == "":
        view = "table"
    else:
        view = sql_answer.view

    suggestion_list = []
    for suggestion in sql_answer.suggestions:
        clean_suggestion = suggestion.strip()
        if clean_suggestion == "":
            continue
        if len(clean_suggestion) > MAX_SUGGESTION_LENGTH:
            continue
        if len(suggestion_list) >= MAX_SUGGESTIONS:
            break
        suggestion_list.append(clean_suggestion)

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
        suggestions=suggestion_list,
    )

    # --- Bước 8: lưu câu hỏi, câu trả lời, số token và nhật ký (MessageItem) ---
    save_answer(organizer_id, question, sql_answer, sql_result, chat_response, model_name)
    return chat_response


def get_chat_messages(organizer_id, conversation_id, before_id):
    # Tin nhắn để hiện lên màn hình (cuộn lên thì truyền before_id = id tin cũ nhất đang hiện).
    # Trả về: MessagePageResponse, hoặc None nếu cuộc trò chuyện không phải của nhà tổ chức này
    conversation = get_conversation(conversation_id, organizer_id)
    if conversation is None:
        return None
    message_list = get_messages_before(conversation_id, before_id, CHAT_PAGE_SIZE)
    # Lấy đủ 1 trang thì có thể vẫn còn tin cũ hơn
    has_more = False
    if len(message_list) == CHAT_PAGE_SIZE:
        has_more = True
    return MessagePageResponse(
        conversation_id=conversation_id, message_list=message_list, has_more=has_more
    )
