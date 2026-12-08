# Vector sự kiện / câu tìm kiếm bằng model embedding của Gemini (gọi API, dùng chung
# GEMINI_API_KEY với chatbot). Chỉ dùng cho ô tìm kiếm (/search): đo trên dữ liệu thật,
# Gemini hiểu tiếng Việt tốt hơn hẳn model chạy trong máy (e5-small), ví dụ
# "chạy bộ cuối tuần" ra đủ 4 sự kiện chạy bộ, "hoi thao cong nghe" (không dấu) ra đúng
# các sự kiện công nghệ. Gợi ý (/recommend) vẫn dùng model trong máy.
#
# Vector sự kiện lưu vào file (khóa = nội dung chữ), nên chỉ gọi API cho sự kiện mới / vừa sửa.

# thư viện chuẩn Python: json, os, threading - đọc ghi file cache, khóa khi nhiều request cùng ghi
import json
import os
import threading

# thư viện chuẩn Python: hashlib - băm nội dung sự kiện làm khóa cache
import hashlib

# thư viện: numpy - tính cosine giữa các vector
import numpy as np

# thư viện: google-genai - SDK chính thức của Google để gọi Gemini
from google import genai
from google.genai import types


# từ file: config.py - thư mục dữ liệu chung
from config import BASE_FOLDER

# ====== Hằng số chỉ dùng trong file này ======
GEMINI_EMBEDDING_MODEL = "gemini-embedding-001"
GEMINI_EMBEDDING_DIMENSION = 768  # cắt còn 768 chiều: đủ chính xác, file cache nhỏ
GEMINI_EMBEDDING_TIMEOUT_SECONDS = 10
GEMINI_EMBEDDING_CACHE_FILE = os.path.join(BASE_FOLDER, "vectors", "gemini_event_vectors.json")

# Gemini nhận tối đa 100 đoạn chữ / lần gọi, gửi 50 cho chắc
BATCH_SIZE = 50
# Nhớ vector của tối đa chừng này câu tìm kiếm gần nhất (gõ lại câu cũ thì không gọi API)
QUERY_CACHE_SIZE = 500

gemini_client = None
vector_by_hash = None  # {mã băm nội dung sự kiện: vector}
query_vector_by_text = {}
cache_lock = threading.Lock()


def get_client():
    # Tạo client ở lần gọi đầu tiên. Không ghi key trong code: client tự đọc GEMINI_API_KEY
    global gemini_client
    if gemini_client is None:
        gemini_client = genai.Client(
            http_options=types.HttpOptions(timeout=GEMINI_EMBEDDING_TIMEOUT_SECONDS * 1000)
        )
    return gemini_client


def call_embedding_api(text_list, task_type):
    # Đổi danh sách chữ thành danh sách vector đã chuẩn hóa độ dài = 1.
    # task_type: RETRIEVAL_DOCUMENT cho sự kiện, RETRIEVAL_QUERY cho câu tìm kiếm
    # (Gemini tạo vector khác nhau cho 2 vai trò để câu hỏi ngắn khớp với đoạn mô tả dài)
    vector_list = []
    for start in range(0, len(text_list), BATCH_SIZE):
        response = get_client().models.embed_content(
            model=GEMINI_EMBEDDING_MODEL,
            contents=text_list[start:start + BATCH_SIZE],
            config=types.EmbedContentConfig(
                task_type=task_type, output_dimensionality=GEMINI_EMBEDDING_DIMENSION
            ),
        )
        for embedding in response.embeddings:
            vector = np.array(embedding.values, dtype=np.float32)
            # Vector cắt bớt chiều (dưới 3072) chưa được chuẩn hóa sẵn
            vector_list.append(vector / np.linalg.norm(vector))
    return vector_list


def load_cache():
    # Đọc file cache vector sự kiện ở lần dùng đầu tiên
    global vector_by_hash
    if vector_by_hash is None:
        vector_by_hash = {}
        if os.path.exists(GEMINI_EMBEDDING_CACHE_FILE):
            with open(GEMINI_EMBEDDING_CACHE_FILE, encoding="utf-8") as cache_file:
                saved = json.load(cache_file)
            if saved.get("model") == GEMINI_EMBEDDING_MODEL:
                for text_hash, value_list in saved["vectors"].items():
                    vector_by_hash[text_hash] = np.array(value_list, dtype=np.float32)
    return vector_by_hash


def save_cache():
    data = {
        "model": GEMINI_EMBEDDING_MODEL,
        "vectors": {key: vector.tolist() for key, vector in vector_by_hash.items()},
    }
    temp_file = GEMINI_EMBEDDING_CACHE_FILE + ".tmp"
    with open(temp_file, "w", encoding="utf-8") as cache_file:
        json.dump(data, cache_file)
    # Ghi file tạm rồi đổi tên: tắt server giữa chừng cũng không hỏng file cache
    os.replace(temp_file, GEMINI_EMBEDDING_CACHE_FILE)


def hash_text(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def get_event_vectors(text_list):
    # Vector của từng đoạn mô tả sự kiện, chỉ gọi API cho đoạn chưa có trong cache
    with cache_lock:
        cache = load_cache()
        hash_list = [hash_text(text) for text in text_list]
        missing_text_list = []
        missing_hash_list = []
        for index in range(len(text_list)):
            if hash_list[index] not in cache and hash_list[index] not in missing_hash_list:
                missing_text_list.append(text_list[index])
                missing_hash_list.append(hash_list[index])
        if len(missing_text_list) > 0:
            new_vector_list = call_embedding_api(missing_text_list, "RETRIEVAL_DOCUMENT")
            for index in range(len(missing_hash_list)):
                cache[missing_hash_list[index]] = new_vector_list[index]
            save_cache()
            print(f"Gemini embedding: đã tạo vector cho {len(missing_text_list)} sự kiện")
        return [cache[text_hash] for text_hash in hash_list]


def get_query_vector(text):
    # Vector của câu tìm kiếm (nhớ lại câu đã gõ để không gọi API lần nữa)
    if text in query_vector_by_text:
        return query_vector_by_text[text]
    vector = call_embedding_api([text], "RETRIEVAL_QUERY")[0]
    if len(query_vector_by_text) >= QUERY_CACHE_SIZE:
        query_vector_by_text.clear()
    query_vector_by_text[text] = vector
    return vector


def rank_by_similarity(query_text, event_id_list, event_text_list):
    # Xếp các sự kiện theo độ giống với câu tìm kiếm (cosine).
    # Trả về [[điểm, event_id], ...] điểm cao đứng trước
    if len(event_id_list) == 0:
        return []
    event_matrix = np.vstack(get_event_vectors(event_text_list))
    score_array = event_matrix @ get_query_vector(query_text)
    pair_list = []
    for index in range(len(event_id_list)):
        pair_list.append([float(score_array[index]), event_id_list[index]])
    pair_list.sort(reverse=True)
    return pair_list
