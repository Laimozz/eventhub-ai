# Controller của chatbot AI cho nhà tổ chức.
# Chỉ kiểm tra quyền và đầu vào rồi gọi services/chat_service.py.
# Khuôn dữ liệu vào/ra ở schemas/chat_schema.py.
#
# Luồng: frontend -> backend Spring (kiểm tra JWT, phiên đăng nhập,
# role ORGANIZER) -> AI service. Backend gửi kèm 2 header:
#   X-Internal-Key : key bí mật chung giữa backend và AI service
#   X-Organizer-Id : id nhà tổ chức, lấy từ JWT (không lấy từ người dùng)

# thư viện: fastapi - gom nhiều API vào 1 nhóm (APIRouter), báo lỗi HTTP (HTTPException),
# đọc header (Header), chạy hàm kiểm tra quyền trước mỗi API (Depends)
from fastapi import APIRouter, HTTPException, Header, Depends

# từ file: config.py - key nội bộ với backend, model LLM, độ dài câu hỏi tối đa
from config import (
    INTERNAL_API_KEY,
    LLM_DEFAULT_MODEL,
    ALLOWED_LLM_MODEL_LIST,
    CHAT_MAX_QUESTION_LENGTH,
)

# từ file: schemas/chat_schema.py - khuôn dữ liệu vào/ra
from schemas.chat_schema import (
    ChatInput,
    ChatResponse,
    MessagePageResponse,
    ConversationListResponse,
    QuotaResponse,
)

# từ file: services/chat_service.py - nghiệp vụ chatbot AI cho nhà tổ chức
from services.chat_service import (
    answer_question,
    get_chat_messages,
    get_chat_conversations,
    get_remaining_tokens,
)

# hàm thư viện fastapi: tạo nhóm API, main.py gắn nhóm này vào app
router = APIRouter()


def get_current_organizer(x_internal_key: str = Header(""), x_organizer_id: int = Header(0)):
    # Chạy trước mọi API chat (qua Depends).
    # Chỉ backend (biết INTERNAL_API_KEY) mới gọi được.
    # Trả về id nhà tổ chức để API dùng
    if INTERNAL_API_KEY == "":
        raise HTTPException(status_code=401, detail="Không có quyền gọi API này")
    if x_internal_key != INTERNAL_API_KEY or x_organizer_id <= 0:
        raise HTTPException(status_code=401, detail="Không có quyền gọi API này")
    return x_organizer_id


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
    return {"conversation_list": get_chat_conversations(organizer_id)}


@router.get("/chat/quota", response_model=QuotaResponse)
def chat_quota(organizer_id: int = Depends(get_current_organizer)):
    # Số token còn lại trong tháng,
    # để frontend hiện "Còn X token" hoặc nút "Mua thêm gói"
    remaining_tokens = get_remaining_tokens(organizer_id)
    return {"organizer_id": organizer_id, "remaining_tokens": remaining_tokens}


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
