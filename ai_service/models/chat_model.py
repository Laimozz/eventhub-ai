# Lớp thực thể của chatbot cho nhà tổ chức (tầng repository và ai/llm_client.py đóng gói).

# thư viện chuẩn Python: datetime - kiểu ngày giờ của tin nhắn
from datetime import datetime

# thư viện chuẩn Python: typing - Any = giá trị kiểu gì cũng được (ô trong bảng kết quả SQL)
from typing import Any

# thư viện: pydantic - khai báo lớp dữ liệu (BaseModel), tự kiểm tra kiểu khi tạo
from pydantic import BaseModel


class ChatQuota(BaseModel):
    # Hạn mức token của nhà tổ chức trong tháng (GET /chat/quota, và bước 1 của POST /chat)
    organizer_id: int
    token_limit: int  # số token mỗi tháng (theo gói đã mua, chưa mua thì mức miễn phí)
    used_tokens: int  # số token đã dùng từ đầu tháng
    remaining_tokens: int  # số token còn lại trong tháng (<= 0 là hết)


class ConversationItem(BaseModel):
    id: int
    title: str
    created_at: datetime
    updated_at: datetime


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
