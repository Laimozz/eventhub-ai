# Bảng chat AI (1 lớp = 1 bảng, dùng chung với chatbot của backend):
#   AiConversation -> bảng ai_conversations (1 cuộc trò chuyện)
#   AiMessage      -> bảng ai_messages (1 tin nhắn)
# Chỉ khai báo các cột AI service dùng.

# thư viện chuẩn Python: datetime - kiểu ngày giờ
from datetime import datetime

# thư viện: pydantic - khai báo lớp dữ liệu (BaseModel), tự kiểm tra kiểu khi tạo
from pydantic import BaseModel


class AiConversation(BaseModel):
    # 1 dòng bảng ai_conversations
    id: int
    title: str
    created_at: datetime
    updated_at: datetime  # lần nói chuyện gần nhất (danh sách xếp theo cột này)


class AiMessage(BaseModel):
    # 1 dòng bảng ai_messages
    id: int
    role: str  # user (nhà tổ chức hỏi) / assistant (AI trả lời)
    # Câu hỏi: chữ thường. Câu trả lời của AI: chuỗi JSON (câu chữ, SQL, bảng kết quả, cách hiện)
    content: str
    created_at: datetime
