# DTO của chatbot cho nhà tổ chức:
#   - API nhận vào / trả ra (routers/organizer_chat_router.py): ChatInput, ChatResponse, MessageItem,
#     MessagePageResponse, ConversationListResponse, ChatQuota
#   - câu trả lời Gemini gửi về (ai/gemini_client.py): SqlAnswer

# thư viện chuẩn Python: datetime - kiểu ngày giờ của tin nhắn
from datetime import datetime

# thư viện chuẩn Python: typing - Any = giá trị kiểu gì cũng được (ô trong bảng kết quả SQL)
from typing import Any

# thư viện: pydantic - khai báo lớp dữ liệu (BaseModel), tự kiểm tra kiểu khi tạo
from pydantic import BaseModel

# từ file: models/ai_chat_model.py - 1 cuộc trò chuyện (bảng ai_conversations)
from models.ai_chat_model import AiConversation


class ChatInput(BaseModel):
    # 1 câu hỏi của nhà tổ chức (POST /chat)
    conversation_id: int = 0  # 0 = bắt đầu cuộc trò chuyện mới
    question: str  # câu hỏi, tối đa CHAT_MAX_QUESTION_LENGTH ký tự
    model_name: str = ""  # để trống = dùng LLM_DEFAULT_MODEL


class ChatResponse(BaseModel):
    # Câu trả lời của 1 câu hỏi
    conversation_id: int
    # sql            : đã chạy SQL, kết quả ở rows
    # clarify        : AI hỏi lại cho rõ, câu hỏi lại ở message
    # refuse         : từ chối (hỏi dữ liệu người khác, đòi sửa/xóa, ngoài phạm vi)
    # quota_exceeded : hết token tháng này
    # not_found      : cuộc trò chuyện không tồn tại / không phải của mình
    type: str
    message: str  # câu nói với nhà tổ chức (tiếng Việt)
    sql: str  # câu SQL AI đã viết (frontend hiện trong nút "Xem SQL")
    rows: list[dict[str, Any]]  # bảng kết quả, mỗi dòng là {tên cột: giá trị}
    # Cách hiện kết quả (services/organizer_chat_service.py, answer_question bước 6):
    # cards  : mỗi dòng 1 card, ảnh ở image_column, tên in đậm ở title_column
    # number : 1 con số lớn · table : bảng · none : không có kết quả SQL
    view: str = "table"
    title_column: str = ""  # cột tên riêng (in đậm), "" nếu không có
    image_column: str = ""  # cột link ảnh, "" nếu không có
    follow_up: str = ""  # câu AI hỏi tiếp, ví dụ "Bạn có muốn xem thêm 5 khách tiếp theo không?"
    suggestions: list[str] = []  # câu gợi ý, frontend hiện thành nút bấm gửi luôn


class SavedAnswer(BaseModel):
    # Phần kèm theo câu trả lời của AI đã lưu: loại câu trả lời, câu SQL, bảng kết quả
    # và cách hiện lúc hỏi (giống ChatResponse)
    type: str
    sql: str
    rows: list[dict[str, Any]]
    view: str = "table"
    title_column: str = ""
    image_column: str = ""
    follow_up: str = ""
    suggestions: list[str] = []


class MessageItem(BaseModel):
    # 1 tin nhắn trong cuộc trò chuyện
    id: int
    role: str  # user (nhà tổ chức hỏi) / assistant (AI trả lời)
    content: str
    created_at: datetime
    answer: SavedAnswer | None = None  # chỉ có ở câu trả lời của AI (tin nhắn cũ thì None)


class MessagePageResponse(BaseModel):
    # 1 trang tin nhắn (cuộn lên thì gọi tiếp với before_id = id tin cũ nhất)
    conversation_id: int
    message_list: list[MessageItem]  # xếp cũ -> mới
    has_more: bool  # còn tin cũ hơn không


class ConversationListResponse(BaseModel):
    conversation_list: list[AiConversation]  # cuộc trò chuyện mới nói chuyện xếp trên


class ChatQuota(BaseModel):
    # Hạn mức token của nhà tổ chức trong tháng (GET /chat/quota, và bước 1 của POST /chat).
    # Tính từ các bảng ai_plans, organizer_ai_subscriptions, ai_usage
    organizer_id: int
    token_limit: int  # số token mỗi tháng (theo gói đã mua, chưa mua thì mức miễn phí)
    used_tokens: int  # số token đã dùng từ đầu tháng
    remaining_tokens: int  # số token còn lại trong tháng (<= 0 là hết)


class SqlAnswer(BaseModel):
    # Câu trả lời Gemini gửi về cho 1 câu hỏi (ai/gemini_client.py, ask_llm_for_sql),
    # đúng khuôn ANSWER_SCHEMA, kèm số token đã dùng
    type: str  # sql / clarify / refuse
    sql: str
    clarify_question: str
    refuse_reason: str
    message: str
    view: str
    title_column: str
    image_column: str
    follow_up: str
    suggestions: list[str]
    empty_message: str = ""  # câu nói khi SQL ra 0 dòng
    input_tokens: int = 0
    output_tokens: int = 0
