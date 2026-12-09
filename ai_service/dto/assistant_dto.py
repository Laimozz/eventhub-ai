# DTO của API trợ lý AI (routers/assistant_router.py).

# thư viện: pydantic - khai báo lớp dữ liệu (BaseModel), tự kiểm tra kiểu khi tạo
from pydantic import BaseModel


class AssistantChatInput(BaseModel):
    # 1 câu hỏi gửi trợ lý AI (POST /assistant/chat)
    message: str
    conversationId: int | None = None  # None = bắt đầu cuộc trò chuyện mới
