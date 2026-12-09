# Controller của chatbot AI cho nhà tổ chức.
# Chỉ kiểm tra quyền và đầu vào rồi gọi services/chat_service.py.
# Khuôn dữ liệu vào/ra (DTO) ở dto/chat_dto.py, lớp thực thể ở models/chat_model.py.
#
# Luồng: frontend -> backend Spring (kiểm tra JWT, phiên đăng nhập,
# role ORGANIZER) -> AI service. Backend gửi kèm 2 header:
#   X-Internal-Key : key bí mật chung giữa backend và AI service
#   X-Organizer-Id : id nhà tổ chức, lấy từ JWT (không lấy từ người dùng)

# thư viện: fastapi - gom nhiều API vào 1 nhóm (APIRouter), báo lỗi HTTP (HTTPException),
# chạy hàm kiểm tra quyền trước mỗi API (Depends)
from fastapi import APIRouter, HTTPException, Depends

# từ file: routers/dependencies.py - kiểm tra quyền (backend gọi thay cho 1 nhà tổ chức)
from routers.dependencies import get_current_organizer

# từ file: config.py - model LLM, độ dài câu hỏi tối đa
from config import LLM_DEFAULT_MODEL, CHAT_MAX_QUESTION_LENGTH

# từ file: dto/chat_dto.py - khuôn dữ liệu vào/ra của API
from dto.chat_dto import (
    ChatInput,
    ChatResponse,
    MessagePageResponse,
    ConversationListResponse,
)

# từ file: models/chat_model.py - hạn mức token (lớp thực thể, trả thẳng cho frontend)
from models.chat_model import ChatQuota

# từ file: services/chat_service.py - nghiệp vụ chatbot AI cho nhà tổ chức
from services.chat_service import (
    answer_question,
    get_chat_messages,
    CHAT_PAGE_SIZE,
)

# từ file: repositories/chat_repository.py - hạn mức token (ChatQuota), danh sách cuộc trò chuyện
from repositories.chat_repository import get_token_quota, get_conversations

# ====== Hằng số chỉ dùng trong file này ======
ALLOWED_LLM_MODEL_LIST = ["gemini-3.5-flash", "gemini-3.5-flash-lite", "gemini-3.8-flash"]

# hàm thư viện fastapi: tạo nhóm API, main.py gắn nhóm này vào app
router = APIRouter()


@router.post("/chat", response_model=ChatResponse)
def chat(chat_input: ChatInput, organizer_id: int = Depends(get_current_organizer)):
    # Nhà tổ chức gửi 1 câu hỏi.
    # Dùng def thường: hàm này chờ Gemini và DB, FastAPI tự chạy ở thread riêng
    question = chat_input.question.strip()
    if question == "":
        raise HTTPException(status_code=400, detail="Câu hỏi đang trống")
    if len(question) > CHAT_MAX_QUESTION_LENGTH:
        raise HTTPException(status_code=400, detail="Câu hỏi quá dài")

    model_name = chat_input.model_name
    if model_name not in ALLOWED_LLM_MODEL_LIST:
        model_name = LLM_DEFAULT_MODEL
    return answer_question(organizer_id, chat_input.conversation_id, question, model_name)


@router.get("/chat/conversations", response_model=ConversationListResponse)
def chat_conversations(organizer_id: int = Depends(get_current_organizer)):
    # Danh sách cuộc trò chuyện (cột bên trái màn hình chat)
    conversation_list = get_conversations(organizer_id, CHAT_PAGE_SIZE)
    return ConversationListResponse(conversation_list=conversation_list)


@router.get("/chat/quota", response_model=ChatQuota)
def chat_quota(organizer_id: int = Depends(get_current_organizer)):
    # Số token còn lại trong tháng,
    # để frontend hiện "Còn X token" hoặc nút "Mua thêm gói"
    return get_token_quota(organizer_id)


@router.get("/chat/{conversation_id}/messages", response_model=MessagePageResponse)
def chat_messages(
    conversation_id: int, before_id: int = 0, organizer_id: int = Depends(get_current_organizer)
):
    # Tin nhắn của 1 cuộc trò chuyện.
    # Mở chat: before_id = 0. Cuộn lên: before_id = id tin cũ nhất đang hiện
    result = get_chat_messages(organizer_id, conversation_id, before_id)
    if result is None:
        raise HTTPException(status_code=404, detail="Không tìm thấy cuộc trò chuyện")
    return result
