# DTO của API chatbot cho nhà tổ chức (routers/chat_router.py).
# ...Input: dữ liệu API nhận vào. ...Response: dữ liệu API trả ra.

# thư viện chuẩn Python: typing - Any = giá trị kiểu gì cũng được (ô trong bảng kết quả SQL)
from typing import Any

# thư viện: pydantic - khai báo lớp dữ liệu (BaseModel), tự kiểm tra kiểu khi tạo
from pydantic import BaseModel

# từ file: models/chat_model.py - tin nhắn, cuộc trò chuyện
from models.chat_model import MessageItem, ConversationItem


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
    # Cách hiện kết quả (services/chat_service.py, answer_question bước 6):
    # cards  : mỗi dòng 1 card, ảnh ở image_column, tên in đậm ở title_column
    # number : 1 con số lớn · table : bảng · none : không có kết quả SQL
    view: str = "table"
    title_column: str = ""  # cột tên riêng (in đậm), "" nếu không có
    image_column: str = ""  # cột link ảnh, "" nếu không có
    follow_up: str = ""  # câu AI hỏi tiếp, ví dụ "Bạn có muốn xem thêm 5 khách tiếp theo không?"
    suggestions: list[str] = []  # câu gợi ý, frontend hiện thành nút bấm gửi luôn


class MessagePageResponse(BaseModel):
    # 1 trang tin nhắn (cuộn lên thì gọi tiếp với before_id = id tin cũ nhất)
    conversation_id: int
    message_list: list[MessageItem]  # xếp cũ -> mới
    has_more: bool  # còn tin cũ hơn không


class ConversationListResponse(BaseModel):
    conversation_list: list[ConversationItem]  # cuộc trò chuyện mới nói chuyện xếp trên
