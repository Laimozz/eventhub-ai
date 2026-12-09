# EventVectorStore: kho vector sự kiện (tầng lưu trữ, giống tầng SQL nhưng cho vector).
# Mỗi sự kiện có 1 vector Gemini (ai/gemini_embedding.py). Kho nằm trên RAM, lưu thêm ra file .npz
# để khởi động lại không phải gọi Gemini lại. Vài nghìn sự kiện x 768 chiều chỉ vài MB,
# tìm gần nhất bằng 1 phép nhân ma trận mất dưới 1ms, nên không cần cơ sở dữ liệu vector riêng.
#
# 2 hàm tìm, đều trả về danh sách EventMatch (sự kiện + điểm giống), giống nhất trước:
#   find_nearest_events  : sự kiện gần 1 câu tìm kiếm (nhờ Gemini đổi câu thành vector) -> "search"
#   find_similar_events  : sự kiện giống 1 nhóm sự kiện gốc (gợi ý cho bạn)  -> nguồn "similar"
# Các hàm còn lại: set_event_vector, remove_event_vector, count_vectors, load_store, save_store

# thư viện: numpy - ma trận vector, nhân ma trận
import numpy

# thư viện chuẩn Python: threading, os - khóa kho khi nhiều thread dùng, đọc/ghi file
import threading
import os

# từ file: config.py - thư mục vector
from config import VECTOR_FOLDER

# từ file: ai/gemini_embedding.py - đổi câu tìm kiếm thành vector
from ai.gemini_embedding import convert_query_to_vector

# từ file: models/event_model.py - 1 sự kiện kèm điểm giống
from models.event_model import EventMatch

# ====== Hằng số chỉ dùng trong file này ======
VECTOR_FILE = os.path.join(VECTOR_FOLDER, "event_vectors.npz")
# Vector chỉ dùng lại được nếu tạo bằng đúng model và đúng cách ghép chữ (make_event_text).
# Đổi 1 trong 2 thì tăng số này: vector cũ tự bị bỏ, tạo lại hết khi khởi động
VECTOR_VERSION = "gemini-embedding-001|768|5"

vector_by_id = {}  # event_id -> vector
matrix_cache = None  # [danh sách id, ma trận] ghép sẵn để tìm nhanh; kho đổi thì về None
store_lock = threading.Lock()


def get_matrix():
    # Ghép các vector thành ma trận (mỗi hàng 1 sự kiện). Phải gọi trong store_lock
    global matrix_cache
    if matrix_cache is None:
        id_list = []
        vector_list = []
        for event_id in vector_by_id:
            id_list.append(event_id)
            vector_list.append(vector_by_id[event_id])
        matrix = numpy.array(vector_list, dtype=numpy.float32)
        matrix_cache = [id_list, matrix]
    return matrix_cache


def set_event_vector(event_id, vector):
    # Thêm vector cho sự kiện mới, hoặc thay vector của sự kiện vừa sửa
    global matrix_cache
    with store_lock:
        vector_by_id[event_id] = vector
        matrix_cache = None


def remove_event_vector(event_id):
    # Xóa vector của sự kiện đã bị xóa khỏi DB
    global matrix_cache
    with store_lock:
        if event_id in vector_by_id:
            del vector_by_id[event_id]
            matrix_cache = None


def count_vectors():
    with store_lock:
        return len(vector_by_id)


def find_nearest_events(query_text: str, top_n: int) -> list[EventMatch]:
    # top_n sự kiện có vector gần câu tìm kiếm nhất.
    # Trả về: list EventMatch, điểm = độ giống cosine, gần nhất trước.
    # Gọi Gemini lỗi (mất mạng, hết lượt) thì trả về danh sách rỗng

    # --- Bước 1: nhờ Gemini đổi câu tìm kiếm thành vector ---
    try:
        query_vector = convert_query_to_vector(query_text)
    except Exception as error:
        print("Tìm kiếm lỗi khi gọi Gemini embedding:", error)
        return []

    # --- Bước 2: so với vector của mọi sự kiện ---
    with store_lock:
        if len(vector_by_id) == 0:
            return []
        id_list, matrix = get_matrix()

    # vector đã chuẩn hóa độ dài 1 nên tích vô hướng chính là độ giống cosine
    # (matrix @ vector: nhân ma trận, ra độ giống của từng sự kiện)
    score_array = matrix @ query_vector
    # hàm thư viện numpy: argsort trả về vị trí xếp từ nhỏ đến lớn; đổi dấu điểm để xếp lớn trước
    position_list = numpy.argsort(-score_array)
    match_list = []
    for position in position_list:
        if len(match_list) >= top_n:
            break
        nearest_match = EventMatch(
            event_id=id_list[position], score=float(score_array[position]), source="search"
        )
        match_list.append(nearest_match)
    return match_list


def find_similar_events(seed_event_id_list: list[int], weight_list: list[float]) -> list[EventMatch]:
    # Điểm giống của TẤT CẢ sự kiện với 1 nhóm sự kiện gốc:
    #   điểm(X) = trung bình có trọng số (weight_list) của cosine(X, từng sự kiện gốc)
    # Sự kiện gốc chưa có vector (vừa tạo) thì bỏ qua.
    # Trả về: list EventMatch (không có chính các sự kiện gốc), giống nhất trước
    with store_lock:
        seed_vector_list = []
        seed_weight_list = []
        for index in range(len(seed_event_id_list)):
            if seed_event_id_list[index] in vector_by_id:
                seed_vector_list.append(vector_by_id[seed_event_id_list[index]])
                seed_weight_list.append(weight_list[index])
        if len(seed_vector_list) == 0:
            return []
        id_list, matrix = get_matrix()

    # Nhân ma trận 1 lần: hàng i, cột j = cosine(sự kiện i, gốc j), rồi lấy trung bình có trọng số
    # (seed_matrix.T: xoay ma trận gốc để mỗi cột là 1 sự kiện gốc)
    seed_matrix = numpy.array(seed_vector_list, dtype=numpy.float32)
    similarity_matrix = matrix @ seed_matrix.T
    weight_array = numpy.array(seed_weight_list, dtype=numpy.float32)
    total_weight = weight_array.sum()
    score_array = similarity_matrix @ weight_array / total_weight
    # hàm thư viện numpy: argsort trả về vị trí xếp từ nhỏ đến lớn; đổi dấu điểm để xếp lớn trước
    position_list = numpy.argsort(-score_array)
    match_list = []
    for position in position_list:
        event_id = id_list[position]
        if event_id in seed_event_id_list:
            continue
        similar_match = EventMatch(
            event_id=event_id, score=float(score_array[position]), source="similar"
        )
        match_list.append(similar_match)
    return match_list


def load_store():
    # Đọc file vector. Trả về True nếu đọc được và đúng phiên bản, False nếu cần tạo lại từ đầu
    if os.path.exists(VECTOR_FILE) == False:
        return False
    saved_file = numpy.load(VECTOR_FILE, allow_pickle=False)
    file_is_old = False
    if "version" not in saved_file.files:
        file_is_old = True
    elif str(saved_file["version"]) != VECTOR_VERSION:
        file_is_old = True
    if file_is_old:
        print("File vector được tạo bằng model hoặc cách ghép chữ khác, sẽ tạo lại toàn bộ vector")
        return False
    id_list = saved_file["id_list"].tolist()
    for row_number in range(len(id_list)):
        set_event_vector(id_list[row_number], saved_file["vectors"][row_number])
    return True


def save_store():
    # Ghi kho vector ra file (ghi file tạm rồi đổi tên, không bao giờ để lại file ghi dở)
    with store_lock:
        if len(vector_by_id) == 0:
            return
        id_list, matrix = get_matrix()
    temp_path = VECTOR_FILE + ".tmp.npz"
    numpy.savez(
        temp_path,
        id_list=numpy.array(id_list, dtype=numpy.int64),
        vectors=matrix,
        version=numpy.array(VECTOR_VERSION),
    )
    os.replace(temp_path, VECTOR_FILE)
