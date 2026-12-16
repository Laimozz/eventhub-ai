# Gọi LLM (Gemini) để đổi câu hỏi của nhà tổ chức thành câu SQL.
# Muốn đổi sang LLM khác (Claude...) chỉ cần viết lại hàm ask_llm_for_sql,
# giữ nguyên đầu vào / đầu ra.

# thư viện chuẩn Python: typing - TextIO (kiểu của file chữ đang mở)
from typing import TextIO

# thư viện: google-genai - SDK chính thức của Google để gọi Gemini
from google import genai

# thư viện: google-genai - lỗi phía máy chủ Google (mã 5xx)
from google.genai import errors

# thư viện: google-genai - các kiểu cấu hình (GenerateContentConfig, Content, Part)
from google.genai import types

# thư viện chuẩn Python: json - đổi chuỗi JSON Gemini trả về thành dict
import json
import os

# thư viện chuẩn Python: time - đo thời gian và chờ giữa 2 lần thử lại
import time

# từ file: config.py - mức suy nghĩ
from config import LLM_THINKING_LEVEL

# từ file: dto/organizer_chat_dto.py - câu trả lời Gemini gửi về
from dto.organizer_chat_dto import SqlAnswer

# ====== Hằng số chỉ dùng trong file này ======
# Gemini quá 60 giây chưa trả lời thì bỏ, báo "hệ thống AI đang bận" (không để API treo)
LLM_TIMEOUT_SECONDS = 60
# Google báo quá tải (lỗi 503) thì chờ rồi gọi lại, lần lượt 1, 2, 4 giây: tối đa 4 lần gọi
LLM_RETRY_WAIT_SECONDS = [1, 2, 4]
# Quá 35 giây thì không gọi lại nữa: 35 + 60 giây chờ lần cuối vẫn dưới 100 giây của frontend
LLM_RETRY_LIMIT_SECONDS = 35
LLM_MAX_TOKENS = 3000  # số token tối đa của 1 câu trả lời (gồm cả token suy nghĩ)
CHAT_PROMPT_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "chat_prompt.md")

# Khuôn câu trả lời: ép Gemini trả về JSON đúng dạng này
# (structured output), để code đọc chắc chắn được.
# Mỗi lần chỉ được chọn 1 trong 3 loại:
#   sql     -> viết được câu SELECT, đem đi chạy
#   clarify -> câu hỏi mơ hồ quá, hỏi lại nhà tổ chức
#   (mỗi câu hỏi chỉ hỏi lại tối đa 1 lần, luật ghi trong prompt)
#   refuse  -> từ chối: hỏi dữ liệu của người khác (no_permission), muốn sửa/xóa dữ liệu (unsafe),
#              hỏi chuyện không liên quan dữ liệu sự kiện (out_of_scope)
ANSWER_SCHEMA = {
    "type": "object",
    "properties": {
        "type": {
            "type": "string",
            "enum": ["sql", "clarify", "refuse"],
        },
        "sql": {"type": "string"},  # chỉ có nội dung khi type = sql
        "clarify_question": {"type": "string"},  # chỉ có nội dung khi type = clarify
        "refuse_reason": {
            "type": "string",
            "enum": ["none", "no_permission", "unsafe", "out_of_scope"],
        },
        "message": {"type": "string"},  # 1 câu tiếng Việt nói với nhà tổ chức
        # Câu nói thay cho message khi SQL chạy ra 0 dòng ("Chưa có sự kiện nào bán hết vé.")
        "empty_message": {"type": "string"},
        # Cách frontend hiện kết quả: cards (danh sách đối tượng có ảnh/tên),
        # number (1 con số lớn), table (bảng thống kê), none (không có kết quả SQL)
        "view": {
            "type": "string",
            "enum": ["cards", "number", "table", "none"],
        },
        "title_column": {"type": "string"},  # cột chứa tên riêng -> frontend in đậm
        "image_column": {"type": "string"},  # cột chứa link ảnh -> frontend hiện ảnh
        "follow_up": {"type": "string"},  # câu hỏi mời đi tiếp ("Xem thêm 5 khách nữa không?")
        "suggestions": {
            "type": "array",
            "items": {"type": "string"},
        },  # nút bấm gửi nhanh
    },
    "required": [
        "type",
        "sql",
        "clarify_question",
        "refuse_reason",
        "message",
        "empty_message",
        "view",
        "title_column",
        "image_column",
        "follow_up",
        "suggestions",
    ],
    "additionalProperties": False,
}

# hàm thư viện google-genai: tạo client. Không ghi key trong code:
# client tự đọc biến môi trường GEMINI_API_KEY
# (config.py đã nạp file .env). Tạo lúc dùng lần đầu, để thiếu key thì các API khác vẫn chạy được
gemini_client = None
system_prompt = None


def get_gemini_client() -> genai.Client:
    # Tạo client Gemini ở lần gọi đầu tiên, các lần sau dùng lại
    global gemini_client
    if gemini_client is None:
        # hàm thư viện google-genai: tạo client, đặt thời gian chờ tối đa (tính bằng mili giây)
        gemini_client = genai.Client(
            http_options=types.HttpOptions(timeout=LLM_TIMEOUT_SECONDS * 1000)
        )
    return gemini_client


def call_gemini(
    model_name: str,
    content_list: list[types.Content],
    generate_config: types.GenerateContentConfig,
) -> types.GenerateContentResponse:
    # Gọi Gemini, riêng lỗi 503 (Google quá tải, thường hết sau vài giây) thì tự gọi lại.
    # Lỗi khác (sai key, hết hạn mức 429, quá thời gian chờ) thì báo ra ngay cho nơi gọi xử lý
    start_time: float = time.monotonic()
    retry_number: int = 0
    while True:
        try:
            # hàm thư viện google-genai: gửi yêu cầu và chờ câu trả lời
            return get_gemini_client().models.generate_content(
                model=model_name,
                contents=content_list,
                config=generate_config,
            )
        except errors.ServerError as error:
            if error.code != 503 or retry_number >= len(LLM_RETRY_WAIT_SECONDS):
                raise
            wait_seconds: int = LLM_RETRY_WAIT_SECONDS[retry_number]
            if time.monotonic() - start_time + wait_seconds > LLM_RETRY_LIMIT_SECONDS:
                raise
            retry_number = retry_number + 1
            print(f"Gemini quá tải (503), chờ {wait_seconds} giây rồi gọi lại lần {retry_number}")
            time.sleep(wait_seconds)


def get_system_prompt() -> str:
    # Đọc prompt (mô tả bảng, luật viết SQL, ví dụ) từ chat_prompt.md ở lần gọi đầu tiên
    global system_prompt
    if system_prompt is None:
        prompt_file: TextIO
        with open(CHAT_PROMPT_FILE, encoding="utf-8") as prompt_file:
            system_prompt = prompt_file.read()
    return system_prompt


def make_refuse_answer(message_text: str) -> SqlAnswer:
    # Câu trả lời "từ chối" dựng sẵn, dùng khi Gemini lỗi, bị chặn hoặc không trả về gì.
    # Trả về: SqlAnswer
    return SqlAnswer(
        type="refuse",
        sql="",
        clarify_question="",
        refuse_reason="unsafe",
        message=message_text,
        empty_message="",
        view="none",
        title_column="",
        image_column="",
        follow_up="",
        suggestions=[],
    )


def make_sql_answer(answer_data: dict) -> SqlAnswer:
    # Đóng gói dict JSON Gemini trả về thành SqlAnswer.
    # JSON thiếu trường thì báo lỗi KeyError (nơi gọi sẽ đổi thành câu từ chối)
    return SqlAnswer(
        type=answer_data["type"],
        sql=answer_data["sql"],
        clarify_question=answer_data["clarify_question"],
        refuse_reason=answer_data["refuse_reason"],
        message=answer_data["message"],
        empty_message=answer_data.get("empty_message", ""),
        view=answer_data["view"],
        title_column=answer_data["title_column"],
        image_column=answer_data["image_column"],
        follow_up=answer_data["follow_up"],
        suggestions=answer_data["suggestions"],
    )


def number_or_zero(number_value: int | None) -> int:
    # Gemini có lúc để trống (None) số token: coi như 0
    if number_value is None:
        return 0
    return number_value


def ask_llm_for_sql(
    question_text: str, history_list: list[dict[str, str]], model_name: str
) -> SqlAnswer:
    # Gửi câu hỏi (kèm vài tin nhắn gần nhất để hiểu ngữ cảnh) cho Gemini.
    #   question     - câu hỏi mới, ví dụ "Tháng này sự kiện nào bán nhiều vé nhất?"
    #   history_list - tin nhắn cũ [{"role": "user"/"assistant", "content": "..."}]
    #   model_name   - tên model Gemini
    # Trả về: SqlAnswer (câu trả lời theo ANSWER_SCHEMA + số token đã dùng)

    # --- Bước 1: ghép lịch sử + câu hỏi mới.
    # Gemini gọi vai trả lời là "model" (không phải "assistant") ---
    content_list: list[types.Content] = []
    old_message: dict[str, str]
    for old_message in history_list:
        role_name: str = "user"
        if old_message["role"] == "assistant":
            role_name = "model"
        # hàm thư viện google-genai: tạo 1 tin nhắn gồm vai trò và nội dung chữ
        content_list.append(
            types.Content(
                role=role_name,
                parts=[types.Part(text=old_message["content"])],
            )
        )
    content_list.append(
        types.Content(
            role="user",
            parts=[types.Part(text=question_text)],
        )
    )

    # --- Bước 2: gọi Gemini ---
    try:
        gemini_response: types.GenerateContentResponse = call_gemini(
            model_name,
            content_list,
            types.GenerateContentConfig(
                system_instruction=get_system_prompt(),  # mô tả bảng, luật viết SQL
                response_mime_type="application/json",  # bắt trả về JSON
                response_json_schema=ANSWER_SCHEMA,  # JSON phải đúng khuôn ở trên
                max_output_tokens=LLM_MAX_TOKENS,
                # ít ngẫu nhiên nhất: cùng câu hỏi cho cùng câu SQL
                temperature=0,
                # Mức suy nghĩ: càng cao càng viết SQL khó tốt hơn nhưng chậm và tốn token hơn
                # ("low" trong config -> types.ThinkingLevel.LOW)
                thinking_config=types.ThinkingConfig(
                    thinking_level=types.ThinkingLevel(LLM_THINKING_LEVEL.upper())
                ),
            ),
        )
    except Exception as error:
        # Lỗi mạng, sai key, hết hạn mức của Google: không làm sập API, báo lại cho nhà tổ chức
        print("Lỗi khi gọi Gemini:", error)
        return make_refuse_answer("Hệ thống AI đang bận, bạn thử lại sau nhé.")

    # --- Bước 3: số token đã dùng (để trừ quota) ---
    token_usage: types.GenerateContentResponseUsageMetadata | None = gemini_response.usage_metadata
    prompt_tokens: int = 0
    cached_tokens: int = 0
    output_tokens: int = 0
    if token_usage is not None:
        prompt_tokens = number_or_zero(token_usage.prompt_token_count)
        # Phần prompt cố định Gemini tự nhớ (cache) thì không tính vào quota của nhà tổ chức
        cached_tokens = number_or_zero(token_usage.cached_content_token_count)
        # Token "suy nghĩ" của model Gemini cũng bị tính tiền như token trả lời
        answer_tokens: int = number_or_zero(token_usage.candidates_token_count)
        thinking_tokens: int = number_or_zero(token_usage.thoughts_token_count)
        output_tokens = answer_tokens + thinking_tokens
    input_tokens: int = prompt_tokens - cached_tokens

    # --- Bước 4: đọc câu trả lời rồi đóng gói thành SqlAnswer ---
    answer_text: str | None = gemini_response.text
    if answer_text is None:
        answer_text = ""
    if answer_text.strip() == "":
        # Rỗng khi bị bộ lọc an toàn của Google chặn
        sql_answer: SqlAnswer = make_refuse_answer("Mình không thể trả lời câu hỏi này.")
    else:
        try:
            # hàm thư viện json: đổi chuỗi JSON thành dict
            answer_data: dict = json.loads(answer_text)
            sql_answer = make_sql_answer(answer_data)
        except json.JSONDecodeError:
            # Câu trả lời bị cắt giữa chừng (vượt LLM_MAX_TOKENS)
            sql_answer = make_refuse_answer("Mình chưa trả lời được, bạn thử hỏi ngắn gọn hơn nhé.")
        except (KeyError, TypeError, ValueError):
            # JSON thiếu trường hoặc sai kiểu
            sql_answer = make_refuse_answer("Mình chưa trả lời được, bạn thử hỏi cách khác nhé.")

    # --- Bước 5: gắn số token đã dùng ---
    sql_answer.input_tokens = input_tokens
    sql_answer.output_tokens = output_tokens
    return sql_answer


def ask_llm_for_answer(
    system_prompt: str,
    history_list: list[dict[str, str]],
    question_text: str,
    model_name: str,
    thinking_level: str,
) -> dict:
    # Trợ lý hỏi đáp (khách hàng, nhân viên, admin): Gemini trả lời bằng chữ, dựa trên
    # dữ liệu server gửi kèm trong question. Không viết SQL, không có JSON schema.
    # Trả về: {"text": câu trả lời ("" nếu lỗi / bị chặn), "input_tokens": số, "output_tokens": số}
    content_list: list[types.Content] = []
    old_message: dict[str, str]
    for old_message in history_list:
        role_name: str = "user"
        if old_message["role"] == "assistant":
            role_name = "model"
        content_list.append(
            types.Content(
                role=role_name,
                parts=[types.Part(text=old_message["content"])],
            )
        )
    content_list.append(
        types.Content(
            role="user",
            parts=[types.Part(text=question_text)],
        )
    )

    try:
        gemini_response: types.GenerateContentResponse = call_gemini(
            model_name,
            content_list,
            types.GenerateContentConfig(
                system_instruction=system_prompt,
                max_output_tokens=LLM_MAX_TOKENS,
                temperature=0.3,
                # ("low" -> types.ThinkingLevel.LOW)
                thinking_config=types.ThinkingConfig(
                    thinking_level=types.ThinkingLevel(thinking_level.upper())
                ),
            ),
        )
    except Exception as error:
        print("Lỗi khi gọi Gemini (trợ lý):", error)
        return {
            "text": "",
            "input_tokens": 0,
            "output_tokens": 0,
        }

    token_usage: types.GenerateContentResponseUsageMetadata | None = gemini_response.usage_metadata
    input_tokens: int = 0
    output_tokens: int = 0
    if token_usage is not None:
        prompt_tokens: int = number_or_zero(token_usage.prompt_token_count)
        cached_tokens: int = number_or_zero(token_usage.cached_content_token_count)
        input_tokens = prompt_tokens - cached_tokens
        answer_tokens: int = number_or_zero(token_usage.candidates_token_count)
        thinking_tokens: int = number_or_zero(token_usage.thoughts_token_count)
        output_tokens = answer_tokens + thinking_tokens
    reply_text: str | None = gemini_response.text
    if reply_text is None:
        reply_text = ""
    return {
        "text": reply_text.strip(),
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
    }
