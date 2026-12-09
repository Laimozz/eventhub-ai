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

# từ file: routers/dependencies.py - lấy (user_id, role) từ JWT
from routers.dependencies import get_current_user_and_role

# từ file: config.py - độ dài câu hỏi tối đa
from config import CHAT_MAX_QUESTION_LENGTH

# từ file: services/assistant_service.py - nghiệp vụ trợ lý
from services import assistant_service

# từ file: repositories/assistant_repository.py - danh sách cuộc trò chuyện của trợ lý
from repositories import assistant_repository

# từ file: dto/assistant_dto.py - câu hỏi gửi trợ lý AI
from dto.assistant_dto import AssistantChatInput

router = APIRouter(prefix="/assistant")


def error_response(status_code: int, message_text: str) -> JSONResponse:
    # Frontend đọc lỗi ở trường "message" (giống backend Spring)
    return JSONResponse(
        status_code=status_code,
        content={"message": message_text},
    )


def check_role(role_name: str) -> JSONResponse | None:
    # Trả về lỗi nếu vai trò không dùng trợ lý này, None nếu được dùng
    if role_name == "ORGANIZER":
        return error_response(
            403, 'Nhà tổ chức vui lòng dùng mục "Trợ lý dữ liệu AI" ở thanh bên trái.'
        )
    if role_name not in assistant_service.ASSISTANT_ROLE_LIST:
        return error_response(403, "Tài khoản không dùng được trợ lý AI.")
    return None


@router.get("/status")
def assistant_status(user_id_and_role: tuple = Depends(get_current_user_and_role)) -> dict:
    if check_role(user_id_and_role[1]) is not None:
        return {"available": False}
    return assistant_service.get_status()


@router.get("/conversations", response_model=None)
def assistant_conversations(
    user_id_and_role: tuple = Depends(get_current_user_and_role),
) -> list[dict] | JSONResponse:
    role_error_response: JSONResponse | None = check_role(user_id_and_role[1])
    if role_error_response is not None:
        return role_error_response
    return assistant_repository.get_conversations(
        user_id_and_role[0], user_id_and_role[1], assistant_service.ASSISTANT_CONVERSATION_LIST_SIZE
    )


@router.get("/conversations/{conversation_id}", response_model=None)
def assistant_conversation(
    conversation_id: int, user_id_and_role: tuple = Depends(get_current_user_and_role)
) -> dict | JSONResponse:
    role_error_response: JSONResponse | None = check_role(user_id_and_role[1])
    if role_error_response is not None:
        return role_error_response
    conversation_detail: dict | None = assistant_service.get_conversation_detail(
        user_id_and_role[0], user_id_and_role[1], conversation_id
    )
    if conversation_detail is None:
        return error_response(404, "Không tìm thấy cuộc trò chuyện.")
    return conversation_detail


@router.delete("/conversations/{conversation_id}", response_model=None)
def assistant_delete(
    conversation_id: int, user_id_and_role: tuple = Depends(get_current_user_and_role)
) -> dict | JSONResponse:
    role_error_response: JSONResponse | None = check_role(user_id_and_role[1])
    if role_error_response is not None:
        return role_error_response
    if (
        assistant_service.remove_conversation(
            user_id_and_role[0], user_id_and_role[1], conversation_id
        )
        == False
    ):
        return error_response(404, "Không tìm thấy cuộc trò chuyện.")
    return {"status": "deleted"}


@router.post("/chat", response_model=None)
def assistant_chat(
    chat_input: AssistantChatInput, user_id_and_role: tuple = Depends(get_current_user_and_role)
) -> dict | JSONResponse:
    # Dùng def thường: chờ Gemini và DB, FastAPI tự chạy ở thread riêng
    role_error_response: JSONResponse | None = check_role(user_id_and_role[1])
    if role_error_response is not None:
        return role_error_response
    question_text: str = chat_input.message.strip()
    if question_text == "":
        return error_response(400, "Câu hỏi đang trống.")
    if len(question_text) > CHAT_MAX_QUESTION_LENGTH:
        return error_response(400, f"Câu hỏi tối đa {CHAT_MAX_QUESTION_LENGTH} ký tự.")

    answer_data: dict | None
    answer_status: str
    answer_status, answer_data = assistant_service.answer(
        user_id_and_role[0], user_id_and_role[1], question_text, chat_input.conversationId
    )
    if answer_status == "not_found":
        return error_response(404, "Không tìm thấy cuộc trò chuyện.")
    if answer_status == "quota":
        return error_response(
            429, "Bạn đã dùng hết lượt hỏi AI hôm nay, quay lại vào ngày mai nhé."
        )
    if answer_status == "llm_error":
        return error_response(503, "Trợ lý AI đang bận, bạn thử lại sau ít phút nhé.")
    if answer_data is None:
        return error_response(503, "Trợ lý AI đang bận, bạn thử lại sau ít phút nhé.")
    return answer_data
