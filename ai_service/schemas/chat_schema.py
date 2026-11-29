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


class MessageItem(BaseModel):
    # 1 tin nhắn trong cuộc trò chuyện
    id: int
    role: str  # user (nhà tổ chức hỏi) / assistant (AI trả lời)
    content: str
    created_at: datetime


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


class QuotaResponse(BaseModel):
    organizer_id: int
    remaining_tokens: int  # số token còn lại trong tháng (<= 0 là hết)
