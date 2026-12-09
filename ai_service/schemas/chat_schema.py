# Khuôn dữ liệu vào/ra của API chatbot cho nhà tổ chức (routers/chat_router.py).

# thư viện chuẩn Python: datetime - kiểu ngày giờ của tin nhắn
from datetime import datetime

# thư viện chuẩn Python: typing - Any = giá trị kiểu gì cũng được (ô trong bảng kết quả SQL)
from typing import Any

# thư viện: pydantic - khai báo khuôn dữ liệu (BaseModel), tự kiểm tra kiểu khi nhận/trả
from pydantic import BaseModel

# ====== DỮ LIỆU NHẬN VÀO ======


class ChatInput(BaseModel):
    # 1 câu hỏi của nhà tổ chức (POST /chat)
    conversation_id: int = 0  # 0 = bắt đầu cuộc trò chuyện mới
    question: str  # câu hỏi, tối đa CHAT_MAX_QUESTION_LENGTH ký tự
    model_name: str = ""  # để trống = dùng LLM_DEFAULT_MODEL


# ====== DỮ LIỆU TRẢ VỀ ======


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
    # Cách hiện kết quả (services/chat_service.py, answer_question bước 6):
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


class ConversationItem(BaseModel):
    id: int
    title: str
    created_at: datetime
    updated_at: datetime


class ConversationListResponse(BaseModel):
    conversation_list: list[ConversationItem]  # cuộc trò chuyện mới nói chuyện xếp trên


class ChatQuota(BaseModel):
    # Hạn mức token của nhà tổ chức trong tháng (GET /chat/quota, và bước 1 của POST /chat)
    organizer_id: int
    token_limit: int  # số token mỗi tháng (theo gói đã mua, chưa mua thì mức miễn phí)
    used_tokens: int  # số token đã dùng từ đầu tháng
    remaining_tokens: int  # số token còn lại trong tháng (<= 0 là hết)


# ====== DỮ LIỆU BÊN TRONG (giữa các tầng, không trả cho frontend) ======


class SqlAnswer(BaseModel):
    # Câu trả lời của Gemini cho 1 câu hỏi (ai/llm_client.py, ask_llm_for_sql),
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
    input_tokens: int = 0
    output_tokens: int = 0


class SqlResult(BaseModel):
    # Kết quả chạy câu SQL của AI (repositories/chat_repository.py, run_llm_sql)
    status: str  # OK / BLOCKED (bị chặn trước khi chạy) / SQL_ERROR (DB báo lỗi)
    rows: list[dict[str, Any]]  # bảng kết quả, mỗi dòng là {tên cột: giá trị}
    error_text: str = ""  # lý do bị chặn / lỗi của DB (chỉ ghi log, không báo người dùng)
