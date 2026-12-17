# Controller của chatbot AI cho nhà tổ chức.
# Chỉ kiểm tra quyền và đầu vào rồi gọi services/organizer_chat_service.py.
# Khuôn dữ liệu vào/ra (DTO) ở dto/organizer_chat_dto.py.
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

# từ file: routers/sql_privacy.py - xóa câu SQL khỏi dữ liệu trước khi gửi cho trình duyệt
from routers.sql_privacy import hide_sql_in_response, hide_sql_in_messages

# từ file: config.py - model LLM, độ dài câu hỏi tối đa
from config import LLM_DEFAULT_MODEL, CHAT_MAX_QUESTION_LENGTH

# từ file: dto/organizer_chat_dto.py - khuôn dữ liệu vào/ra của API
from dto.organizer_chat_dto import (
    ChatInput,
    ChatResponse,
    MessagePageResponse,
    ConversationListResponse,
    ChatQuota,
)

# từ file: models/ai_chat_model.py - 1 cuộc trò chuyện (bảng ai_conversations)
from models.ai_chat_model import AiConversation

# từ file: services/organizer_chat_service.py - nghiệp vụ chatbot AI cho nhà tổ chức
from services.organizer_chat_service import (
    answer_question,
    get_chat_messages,
    CHAT_PAGE_SIZE,
)

# từ file: repositories/organizer_chat_repository.py - hạn mức token (ChatQuota), danh sách cuộc trò chuyện
from repositories.organizer_chat_repository import get_token_quota, get_conversations

# ====== Hằng số chỉ dùng trong file này ======
ALLOWED_LLM_MODEL_LIST = ["gemini-3.5-flash", "gemini-3.5-flash-lite", "gemini-3.8-flash"]

# hàm thư viện fastapi: tạo nhóm API, main.py gắn nhóm này vào app
router = APIRouter()


@router.post("/chat", response_model=ChatResponse)
def chat(chat_input: ChatInput, organizer_id: int = Depends(get_current_organizer)) -> ChatResponse:
    # Nhà tổ chức gửi 1 câu hỏi.
    # Dùng def thường: hàm này chờ Gemini và DB, FastAPI tự chạy ở thread riêng
    question_text: str = chat_input.question.strip()
    if question_text == "":
        raise HTTPException(
            status_code=400,
            detail="Câu hỏi đang trống",
        )
    if len(question_text) > CHAT_MAX_QUESTION_LENGTH:
        raise HTTPException(
            status_code=400,
            detail="Câu hỏi quá dài",
        )

    model_name: str = chat_input.model_name
    if model_name not in ALLOWED_LLM_MODEL_LIST:
        model_name = LLM_DEFAULT_MODEL
    # SQL đã lưu vào ai_query_logs trong answer_question, không gửi ra ngoài
    return hide_sql_in_response(
        answer_question(organizer_id, chat_input.conversation_id, question_text, model_name)
    )


@router.get("/chat/conversations", response_model=ConversationListResponse)
def chat_conversations(
    organizer_id: int = Depends(get_current_organizer),
) -> ConversationListResponse:
    # Danh sách cuộc trò chuyện (cột bên trái màn hình chat)
    conversation_list: list[AiConversation] = get_conversations(organizer_id, CHAT_PAGE_SIZE)
    return ConversationListResponse(conversation_list=conversation_list)


@router.get("/chat/quota", response_model=ChatQuota)
def chat_quota(organizer_id: int = Depends(get_current_organizer)) -> ChatQuota:
    # Số token còn lại trong tháng,
    # để frontend hiện "Còn X token" hoặc nút "Mua thêm gói"
    return get_token_quota(organizer_id)


@router.get("/chat/{conversation_id}/messages", response_model=MessagePageResponse)
def chat_messages(
    conversation_id: int, before_id: int = 0, organizer_id: int = Depends(get_current_organizer)
) -> MessagePageResponse:
    # Tin nhắn của 1 cuộc trò chuyện.
    # Mở chat: before_id = 0. Cuộn lên: before_id = id tin cũ nhất đang hiện
    message_page_response: MessagePageResponse | None = get_chat_messages(
        organizer_id, conversation_id, before_id
    )
    if message_page_response is None:
        raise HTTPException(
            status_code=404,
            detail="Không tìm thấy cuộc trò chuyện",
        )
    hide_sql_in_messages(message_page_response.message_list)
    return message_page_response
