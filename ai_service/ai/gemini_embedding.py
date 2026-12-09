# GeminiEmbedding: đổi chữ thành vector bằng model embedding của Gemini (gọi API, dùng chung
# GEMINI_API_KEY với chatbot). Đây là model DUY NHẤT của phần gợi ý và tìm kiếm:
#   - nội dung sự kiện -> vector (task RETRIEVAL_DOCUMENT), lưu vào kho vector (ai/event_vector_store.py)
#   - câu người dùng gõ -> vector (task RETRIEVAL_QUERY), đem so với vector sự kiện
# Gemini tạo vector khác nhau cho 2 vai trò để câu hỏi ngắn khớp được với đoạn mô tả dài.
# Vector luôn được chuẩn hóa độ dài = 1, nên độ giống cosine = tích vô hướng của 2 vector.
#
# Các hàm: make_event_text, convert_events_to_vectors, convert_query_to_vector

# thư viện chuẩn Python: threading, time - khóa bộ nhớ các câu tìm kiếm vừa gõ, chờ khi hết lượt
import threading
import time

# thư viện: numpy - vector
import numpy as np

# thư viện: google-genai - SDK chính thức của Google để gọi Gemini
from google import genai
from google.genai import types

# ====== Hằng số chỉ dùng trong file này ======
GEMINI_EMBEDDING_MODEL = "gemini-embedding-001"
GEMINI_EMBEDDING_DIMENSION = 768  # cắt còn 768 chiều: đủ chính xác, file vector nhỏ
GEMINI_EMBEDDING_TIMEOUT_SECONDS = 10
# Gemini nhận tối đa 100 đoạn chữ / lần gọi, gửi 50 cho chắc
BATCH_SIZE = 50
# Gói miễn phí của Gemini chỉ cho 100 đoạn chữ / phút: tạo vector sự kiện mà bị báo hết lượt
# (lỗi 429) thì chờ bấy nhiêu giây rồi gửi lại, tối đa EMBEDDING_RETRY_COUNT lần
EMBEDDING_RETRY_SECONDS = 61
EMBEDDING_RETRY_COUNT = 3
# Nhớ vector của tối đa chừng này câu tìm kiếm gần nhất (gõ lại câu cũ thì không gọi API)
QUERY_CACHE_SIZE = 500

gemini_client = None
query_vector_by_text: dict[str, np.ndarray] = {}  # {câu tìm kiếm: vector}
query_cache_lock = threading.Lock()


def make_event_text(event_row: dict) -> str:
    # Ghép nội dung 1 sự kiện thành 1 đoạn chữ để đổi thành vector:
    # tên, thể loại, khách mời, thành phố, mô tả.
    # Có thành phố để câu như "âm nhạc ở Hà Nội" cũng tìm đúng.
    part_list: list[str] = [event_row["name"], "Thể loại: " + str(event_row["category_name"])]
    if event_row["guests"] is not None:
        part_list.append("Khách mời: " + event_row["guests"])
    if event_row["city"] is not None:
        part_list.append("Thành phố: " + event_row["city"])
    if event_row["description"] is not None:
        part_list.append(event_row["description"])
    return ". ".join(part_list)


def call_embedding_api(text_list: list[str], task_type: str) -> list[np.ndarray]:
    # Gọi Gemini đổi danh sách chữ thành danh sách vector (độ dài = 1), mỗi lần gửi BATCH_SIZE đoạn
    global gemini_client
    if gemini_client is None:
        # Không ghi key trong code: client tự đọc GEMINI_API_KEY
        gemini_client = genai.Client(
            http_options=types.HttpOptions(timeout=GEMINI_EMBEDDING_TIMEOUT_SECONDS * 1000)
        )
    vector_list: list[np.ndarray] = []
    batch_start_position: int
    for batch_start_position in range(0, len(text_list), BATCH_SIZE):
        # Các đoạn chữ gửi trong lần gọi này (types.PartUnion: kiểu "1 phần nội dung" của Gemini)
        batch_text_list: list[types.PartUnion] = []
        text_item: str
        for text_item in text_list[batch_start_position : batch_start_position + BATCH_SIZE]:
            batch_text_list.append(text_item)
        gemini_response: types.EmbedContentResponse = gemini_client.models.embed_content(
            model=GEMINI_EMBEDDING_MODEL,
            contents=batch_text_list,
            config=types.EmbedContentConfig(
                task_type=task_type, output_dimensionality=GEMINI_EMBEDDING_DIMENSION
            ),
        )
        if gemini_response.embeddings is None:
            raise RuntimeError("Gemini embedding không trả về vector nào")
        embedding_item: types.ContentEmbedding
        for embedding_item in gemini_response.embeddings:
            text_vector: np.ndarray = np.array(embedding_item.values, dtype=np.float32)
            # Vector cắt bớt chiều (dưới 3072) chưa được chuẩn hóa sẵn
            vector_list.append(text_vector / np.linalg.norm(text_vector))
    return vector_list


def convert_events_to_vectors(text_list: list[str]) -> list[np.ndarray]:
    # Đổi nội dung nhiều sự kiện thành vector (thread nền dùng khi tạo / cập nhật kho vector).
    # Bị báo hết lượt trong phút (429) thì chờ rồi gửi lại
    if len(text_list) == 0:
        return []
    retry_number: int = 0
    while True:
        try:
            return call_embedding_api(text_list, "RETRIEVAL_DOCUMENT")
        except genai.errors.ClientError as error:
            # Lỗi khác 429, hoặc đã thử đủ số lần: báo lỗi ra ngoài
            if error.code != 429:
                raise
            retry_number = retry_number + 1
            if retry_number >= EMBEDDING_RETRY_COUNT:
                raise
            print(
                f"Gemini embedding hết lượt trong phút, chờ {EMBEDDING_RETRY_SECONDS} giây rồi gửi lại"
            )
            time.sleep(EMBEDDING_RETRY_SECONDS)


def convert_query_to_vector(query_text: str) -> np.ndarray:
    # Đổi câu người dùng gõ thành 1 vector (câu vừa gõ rồi thì lấy lại, không gọi API)
    with query_cache_lock:
        if query_text in query_vector_by_text:
            return query_vector_by_text[query_text]
    text_vector: np.ndarray = call_embedding_api([query_text], "RETRIEVAL_QUERY")[0]
    with query_cache_lock:
        if len(query_vector_by_text) >= QUERY_CACHE_SIZE:
            query_vector_by_text.clear()
        query_vector_by_text[query_text] = text_vector
    return text_vector
