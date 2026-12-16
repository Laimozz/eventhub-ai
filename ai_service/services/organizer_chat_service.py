# OrganizerChatService: chatbot AI cho nhà tổ chức (Text-to-SQL).
#   answer_question   : UC "Chat với trợ lý dữ liệu AI" (POST /chat) -> ChatResponse
#   get_chat_messages : tin nhắn của 1 cuộc trò chuyện (GET /chat/{id}/messages) -> MessagePageResponse

# thư viện chuẩn Python: json - đọc câu trả lời đã lưu dạng JSON
import json

# từ file: config.py - độ dài tên cuộc trò chuyện
from config import CHAT_TITLE_LENGTH

# từ file: repositories/organizer_chat_repository.py - tầng SQL của chatbot
from repositories.organizer_chat_repository import (
    get_token_quota,
    create_conversation,
    get_conversation,
    get_recent_messages,
    run_llm_sql,
    save_answer,
)

# từ file: ai/gemini_client.py - hỏi Gemini để đổi câu hỏi thành SQL
from ai.gemini_client import ask_llm_for_sql

# từ file: ai/read_only_query_guard.py - chỉ cho phép 1 câu SELECT
from ai.read_only_query_guard import check_sql_is_select

# từ file: dto/organizer_chat_dto.py - dữ liệu trả cho frontend
from dto.organizer_chat_dto import (
    ChatResponse,
    MessageItem,
    MessagePageResponse,
    SavedAnswer,
    ChatQuota,
    SqlAnswer,
)

# từ file: models/ai_chat_model.py - bảng ai_conversations, ai_messages
from models.ai_chat_model import AiConversation, AiMessage

# ====== Hằng số chỉ dùng trong file này ======
CHAT_PAGE_SIZE = 20  # mỗi lần cuộn lên lấy 20 tin nhắn
LLM_HISTORY_COUNT = 6  # gửi kèm 6 tin nhắn gần nhất để Gemini hiểu ngữ cảnh
MAX_SUGGESTIONS = 3  # tối đa 3 nút gợi ý
MAX_SUGGESTION_LENGTH = 80  # nút gợi ý dài quá thì bỏ
VIEW_LIST = ["cards", "number", "table"]


def make_message_item(ai_message: AiMessage) -> MessageItem:
    # Đổi 1 dòng ai_messages thành MessageItem để hiện lên màn hình.
    # Câu trả lời của AI được lưu dạng JSON: tách ra câu chữ (content) và phần kèm theo (answer).
    # Tin nhắn chỉ có chữ (câu hỏi, hoặc JSON hỏng) thì answer = None
    plain_message: MessageItem = MessageItem(
        id=ai_message.id,
        role=ai_message.role,
        content=ai_message.content,
        created_at=ai_message.created_at,
        answer=None,
    )
    if ai_message.role != "assistant":
        return plain_message
    if ai_message.content.startswith("{") == False:
        return plain_message
    try:
        saved_data: dict = json.loads(ai_message.content)
        # Tin nhắn cũ có thể chưa có các trường cách hiện: lấy giá trị mặc định
        saved_answer: SavedAnswer = SavedAnswer(
            type=saved_data["type"],
            sql=saved_data["sql"],
            rows=saved_data["rows"],
            view=saved_data.get("view", "table"),
            title_column=saved_data.get("title_column", ""),
            image_column=saved_data.get("image_column", ""),
            follow_up=saved_data.get("follow_up", ""),
            suggestions=saved_data.get("suggestions", []),
        )
        answer_text: str = saved_data["message"]
    except (ValueError, KeyError):
        return plain_message
    return MessageItem(
        id=ai_message.id,
        role=ai_message.role,
        content=answer_text,
        created_at=ai_message.created_at,
        answer=saved_answer,
    )


def make_short_response(
    conversation_id: int, response_type: str, message_text: str
) -> ChatResponse:
    # Câu trả lời không có kết quả SQL (hết token, không tìm thấy cuộc trò chuyện)
    return ChatResponse(
        conversation_id=conversation_id,
        type=response_type,
        message=message_text,
        sql="",
        rows=[],
        view="none",
        title_column="",
        image_column="",
        follow_up="",
        suggestions=[],
    )


# ================= UC: CHAT VỚI TRỢ LÝ DỮ LIỆU AI =================


def answer_question(
    organizer_id: int, conversation_id: int, question_text: str, model_name: str
) -> ChatResponse:
    # 1 câu hỏi của nhà tổ chức. conversation_id = 0 là bắt đầu cuộc trò chuyện mới

    # --- Bước 1: còn token trong tháng không ---
    chat_quota: ChatQuota = get_token_quota(organizer_id)
    if chat_quota.remaining_tokens <= 0:
        return make_short_response(
            conversation_id,
            "quota_exceeded",
            "Bạn đã dùng hết lượt chat AI tháng này. Hãy mua thêm gói để tiếp tục.",
        )

    # --- Bước 2: cuộc trò chuyện: chưa có thì tạo mới, có rồi thì phải là của mình ---
    ai_conversation: AiConversation | None
    if conversation_id <= 0:
        ai_conversation = create_conversation(organizer_id, question_text[:CHAT_TITLE_LENGTH])
    else:
        ai_conversation = get_conversation(conversation_id, organizer_id)
    if ai_conversation is None:
        return make_short_response(conversation_id, "not_found", "Không tìm thấy cuộc trò chuyện.")

    # --- Bước 3: vài tin nhắn gần nhất làm ngữ cảnh cho Gemini. Với câu trả lời cũ, gửi kèm
    #     câu SQL đã chạy (để hiểu "xem thêm") và câu AI đã hỏi tiếp (để hiểu "có" là trả lời gì) ---
    history_list: list[dict[str, str]] = []  # [{"role": "user"/"assistant", "content": câu chữ}]
    ai_message: AiMessage
    for ai_message in get_recent_messages(ai_conversation.id, 0, LLM_HISTORY_COUNT):
        old_message: MessageItem = make_message_item(ai_message)
        history_text: str = old_message.content
        if old_message.answer is not None:
            if old_message.answer.sql != "":
                row_count: int = len(old_message.answer.rows)
                history_text = history_text + " (SQL đã chạy, ra " + str(row_count) + " dòng: "
                history_text = history_text + old_message.answer.sql + ")"
            if old_message.answer.follow_up != "":
                history_text = history_text + " " + old_message.answer.follow_up
        history_list.append(
            {
                "role": old_message.role,
                "content": history_text,
            }
        )

    # --- Bước 4: hỏi Gemini: viết SQL / hỏi lại / từ chối ---
    sql_answer: SqlAnswer = ask_llm_for_sql(question_text, history_list, model_name)
    sql_answer.sql = sql_answer.sql.strip()
    while sql_answer.sql.endswith(";"):
        sql_answer.sql = sql_answer.sql[:-1].strip()

    # --- Bước 5: Gemini viết SQL thì kiểm tra chỉ là 1 câu SELECT, rồi chạy bằng tài khoản
    #     ai_readonly (DB tự lọc theo nhà tổ chức nhờ Row Level Security) ---
    row_list: list[dict] = []  # bảng kết quả: mỗi dòng {tên cột: giá trị}
    query_status: str = sql_answer.type.upper()  # OK / BLOCKED / SQL_ERROR / CLARIFY / REFUSE
    error_text: str = ""
    if sql_answer.type == "sql":
        error_text = check_sql_is_select(sql_answer.sql)
        if error_text != "":
            query_status = "BLOCKED"
        else:
            try:
                row_list = run_llm_sql(sql_answer.sql, organizer_id)
                query_status = "OK"
            except Exception as error:
                # SQL sai tên cột, chạy quá giờ, bảng không được phép...
                query_status = "SQL_ERROR"
                error_text = str(error)

    # --- Bước 6: câu nói với nhà tổ chức và cách hiện kết quả.
    #     AI đã chọn cách hiện, ở đây kiểm tra lại cho hợp với bảng kết quả ---
    message_text: str = sql_answer.message
    follow_up_text: str = sql_answer.follow_up.strip()
    if sql_answer.type == "clarify":
        message_text = sql_answer.clarify_question
    if query_status == "BLOCKED":
        message_text = "Mình không thực hiện được câu hỏi này."
        follow_up_text = ""
    if query_status == "SQL_ERROR":
        message_text = "Mình chưa lấy được dữ liệu, bạn thử hỏi cách khác nhé."
        follow_up_text = ""
    # SQL chạy được nhưng 0 dòng: message viết TRƯỚC khi chạy SQL ("Top 5 sự kiện...") sẽ sai,
    # nên đổi sang câu dành cho trường hợp không có dữ liệu, và bỏ lời mời "xem thêm"
    no_rows: bool = query_status == "OK" and len(row_list) == 0
    if no_rows:
        message_text = sql_answer.empty_message.strip()
        if message_text == "":
            message_text = "Chưa có dữ liệu nào khớp với câu hỏi này."
        follow_up_text = ""

    column_name_list: list[str] = []
    column_name: str
    if len(row_list) > 0:
        for column_name in row_list[0]:
            column_name_list.append(column_name)
    title_column: str = ""
    if sql_answer.title_column in column_name_list:
        title_column = sql_answer.title_column
    image_column: str = ""
    if sql_answer.image_column in column_name_list:
        image_column = sql_answer.image_column

    view_type: str = sql_answer.view
    if sql_answer.type != "sql":
        view_type = "none"
    elif view_type not in VIEW_LIST:
        view_type = "table"
    elif view_type == "number" and len(row_list) != 1:
        view_type = "table"
    elif view_type == "cards" and title_column == "":
        view_type = "table"

    suggestion_list: list[str] = []
    suggestion_text: str
    for suggestion_text in sql_answer.suggestions:
        clean_suggestion_text: str = suggestion_text.strip()
        if no_rows and clean_suggestion_text.lower().startswith(("xem thêm", "xem tiếp")):
            continue  # không có dòng nào thì không có gì để xem thêm
        if clean_suggestion_text != "" and len(clean_suggestion_text) <= MAX_SUGGESTION_LENGTH:
            if len(suggestion_list) < MAX_SUGGESTIONS:
                suggestion_list.append(clean_suggestion_text)

    chat_response: ChatResponse = ChatResponse(
        conversation_id=ai_conversation.id,
        type=sql_answer.type,
        message=message_text,
        sql=sql_answer.sql,
        rows=row_list,
        view=view_type,
        title_column=title_column,
        image_column=image_column,
        follow_up=follow_up_text,
        suggestions=suggestion_list,
    )

    # --- Bước 7: lưu câu hỏi, câu trả lời, số token, nhật ký; trả về ChatResponse ---
    save_answer(
        organizer_id, question_text, model_name, sql_answer, query_status, error_text, chat_response
    )
    return chat_response


def get_chat_messages(
    organizer_id: int, conversation_id: int, before_id: int
) -> MessagePageResponse | None:
    # Tin nhắn để hiện lên màn hình (cuộn lên thì truyền before_id = id tin cũ nhất đang hiện).
    # Cuộc trò chuyện không phải của nhà tổ chức này thì trả về None
    if get_conversation(conversation_id, organizer_id) is None:
        return None
    message_list: list[MessageItem] = []
    ai_message: AiMessage
    for ai_message in get_recent_messages(conversation_id, before_id, CHAT_PAGE_SIZE):
        message_list.append(make_message_item(ai_message))
    has_more: bool = False
    if len(message_list) == CHAT_PAGE_SIZE:
        has_more = True  # lấy đủ 1 trang thì có thể vẫn còn tin cũ hơn
    return MessagePageResponse(
        conversation_id=conversation_id, message_list=message_list, has_more=has_more
    )
