# Controller của trợ lý hỏi đáp (bong bóng chat góc phải) cho khách hàng, nhân viên, admin.
# Giữ đúng khuôn dữ liệu mà bong bóng chat của frontend đang dùng
# (src/features/chatbot/api/chatbot-api.ts), nên frontend chỉ đổi đường dẫn.
#
#   GET    /assistant/status               : trợ lý có dùng được không (đã có GEMINI_API_KEY)
#   GET    /assistant/conversations        : lịch sử trò chuyện của mình
#   GET    /assistant/conversations/{id}   : tin nhắn của 1 cuộc trò chuyện
#   POST   /assistant/chat                 : gửi câu hỏi
#   DELETE /assistant/conversations/{id}   : xóa 1 cuộc trò chuyện
#
# user_id và vai trò lấy từ JWT (cookie access_token), không lấy từ body hay URL.

# thư viện: fastapi - nhóm API, kiểm tra quyền (Depends), trả lỗi dạng JSON
from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse

# thư viện: pydantic - khuôn dữ liệu nhận vào
from pydantic import BaseModel

# từ file: routers/dependencies.py - lấy (user_id, role) từ JWT
from routers.dependencies import get_current_user_and_role

# từ file: config.py - độ dài câu hỏi tối đa
from config import CHAT_MAX_QUESTION_LENGTH

# từ file: services/assistant_service.py - nghiệp vụ trợ lý
from services import assistant_service

# từ file: repositories/assistant_repository.py - danh sách cuộc trò chuyện của trợ lý
from repositories import assistant_repository

router = APIRouter(prefix="/assistant")


class AssistantChatInput(BaseModel):
    message: str
    conversationId: int | None = None


def error_response(status_code, message):
    # Frontend đọc lỗi ở trường "message" (giống backend Spring)
    return JSONResponse(status_code=status_code, content={"message": message})


def check_role(role):
    # Trả về lỗi nếu vai trò không dùng trợ lý này, None nếu được dùng
    if role == "ORGANIZER":
        return error_response(
            403, "Nhà tổ chức vui lòng dùng mục \"Trợ lý dữ liệu AI\" ở thanh bên trái."
        )
    if role not in assistant_service.ASSISTANT_ROLE_LIST:
        return error_response(403, "Tài khoản không dùng được trợ lý AI.")
    return None


@router.get("/status")
def assistant_status(user: tuple = Depends(get_current_user_and_role)):
    if check_role(user[1]) is not None:
        return {"available": False}
    return assistant_service.get_status()


@router.get("/conversations")
def assistant_conversations(user: tuple = Depends(get_current_user_and_role)):
    error = check_role(user[1])
    if error is not None:
        return error
    return assistant_repository.get_conversations(
        user[0], user[1], assistant_service.ASSISTANT_CONVERSATION_LIST_SIZE
    )


@router.get("/conversations/{conversation_id}")
def assistant_conversation(conversation_id: int, user: tuple = Depends(get_current_user_and_role)):
    error = check_role(user[1])
    if error is not None:
        return error
    detail = assistant_service.get_conversation_detail(user[0], user[1], conversation_id)
    if detail is None:
        return error_response(404, "Không tìm thấy cuộc trò chuyện.")
    return detail


@router.delete("/conversations/{conversation_id}")
def assistant_delete(conversation_id: int, user: tuple = Depends(get_current_user_and_role)):
    error = check_role(user[1])
    if error is not None:
        return error
    if assistant_service.remove_conversation(user[0], user[1], conversation_id) == False:
        return error_response(404, "Không tìm thấy cuộc trò chuyện.")
    return {"status": "deleted"}


@router.post("/chat")
def assistant_chat(chat_input: AssistantChatInput, user: tuple = Depends(get_current_user_and_role)):
    # Dùng def thường: chờ Gemini và DB, FastAPI tự chạy ở thread riêng
    error = check_role(user[1])
    if error is not None:
        return error
    question = chat_input.message.strip()
    if question == "":
        return error_response(400, "Câu hỏi đang trống.")
    if len(question) > CHAT_MAX_QUESTION_LENGTH:
        return error_response(400, f"Câu hỏi tối đa {CHAT_MAX_QUESTION_LENGTH} ký tự.")

    code, result = assistant_service.answer(user[0], user[1], question, chat_input.conversationId)
    if code == "not_found":
        return error_response(404, "Không tìm thấy cuộc trò chuyện.")
    if code == "quota":
        return error_response(429, "Bạn đã dùng hết lượt hỏi AI hôm nay, quay lại vào ngày mai nhé.")
    if code == "llm_error":
        return error_response(503, "Trợ lý AI đang bận, bạn thử lại sau ít phút nhé.")
    return result
