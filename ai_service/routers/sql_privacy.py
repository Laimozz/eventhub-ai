# Không để câu SQL của AI lọt ra trình duyệt (lộ tên bảng, tên cột của database).
# Chỉ xóa ở dữ liệu GỬI ĐI, sau khi services đã lưu xong. SQL vẫn còn đủ ở server:
#   - bảng ai_query_logs (sql_text): xem lại câu nào AI làm sai
#   - bảng ai_messages (content)   : ngữ cảnh cho câu hỏi sau ("xem thêm")

# thư viện chuẩn Python: re - tìm đoạn chữ trông giống câu SQL
import re

# từ file: dto/organizer_chat_dto.py - dữ liệu trả cho frontend
from dto.organizer_chat_dto import ChatResponse, MessageItem, SavedAnswer

# ====== Hằng số chỉ dùng trong file này ======
SAFE_MESSAGE = "Mình không hiện được nội dung này."
# Khối code ```...```, câu SELECT ... FROM, WITH ... AS (, hoặc JSON câu trả lời bị hỏng
SQL_PATTERN = re.compile(
    r"```|\bselect\b.+\bfrom\b|\bwith\b.+\bas\s*\(|\"sql\"\s*:", re.IGNORECASE | re.DOTALL
)


def hide_sql_in_text(text: str) -> str:
    # Người dùng có thể dụ AI chép câu SQL vào câu trả lời: thay bằng câu an toàn
    if SQL_PATTERN.search(text):
        return SAFE_MESSAGE
    return text


def hide_sql_in_answer(answer: ChatResponse | SavedAnswer) -> None:
    # Phần kèm theo câu trả lời: câu SQL, câu hỏi tiếp, nút gợi ý, ô chữ trong bảng kết quả
    answer.sql = ""
    answer.follow_up = hide_sql_in_text(answer.follow_up)
    answer.suggestions = [text for text in answer.suggestions if not SQL_PATTERN.search(text)]
    for row_data in answer.rows:
        for column_name, cell_value in row_data.items():
            if isinstance(cell_value, str):
                row_data[column_name] = hide_sql_in_text(cell_value)


def hide_sql_in_response(chat_response: ChatResponse) -> ChatResponse:
    # Câu trả lời vừa hỏi (POST /chat)
    chat_response.message = hide_sql_in_text(chat_response.message)
    hide_sql_in_answer(chat_response)
    return chat_response


def hide_sql_in_messages(message_list: list[MessageItem]) -> None:
    # Tin nhắn cũ (GET /chat/{id}/messages). Chữ do chính người dùng gõ thì giữ nguyên
    for message_item in message_list:
        if message_item.role != "assistant":
            continue
        message_item.content = hide_sql_in_text(message_item.content)
        if message_item.answer is not None:
            hide_sql_in_answer(message_item.answer)
