# EventVectorStore: kho vector sự kiện (tầng lưu trữ, giống tầng SQL nhưng cho vector).
# Mỗi sự kiện có 2 vector Gemini (ai/gemini_embedding.py), xếp thành mảng 2 x 768:
# hàng SEARCH_ROW để so với câu tìm kiếm, hàng SIMILAR_ROW để so sự kiện với sự kiện.
# Kho nằm trên RAM, lưu thêm ra file .npz
# để khởi động lại không phải gọi Gemini lại. Vài nghìn sự kiện x 768 chiều chỉ vài MB,
# tìm gần nhất bằng 1 phép nhân ma trận mất dưới 1ms, nên không cần cơ sở dữ liệu vector riêng.
#
# 2 hàm tìm, đều trả về dict {id sự kiện: điểm giống}, giống nhất đứng trước:
#   find_nearest_events  : sự kiện gần 1 câu tìm kiếm (nhờ Gemini đổi câu thành vector)
#   find_similar_events  : sự kiện giống 1 nhóm sự kiện gốc (gợi ý cho bạn)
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

# ====== Hằng số chỉ dùng trong file này ======
VECTOR_FILE = os.path.join(VECTOR_FOLDER, "event_vectors.npz")
# Vector chỉ dùng lại được nếu tạo bằng đúng model và đúng cách ghép chữ (make_search_text, make_similar_text).
# Đổi 1 trong 2 thì tăng số này: vector cũ tự bị bỏ, tạo lại hết khi khởi động
VECTOR_VERSION = "gemini-embedding-2|768|6"
SEARCH_ROW = 0
SIMILAR_ROW = 1

vector_by_id: dict[int, numpy.ndarray] = {}  # {id sự kiện: mảng 2 x 768}
# (danh sách id, ma trận) ghép sẵn để tìm nhanh; kho đổi thì về None
event_matrix_cache: tuple[list[int], numpy.ndarray] | None = None
store_lock = threading.Lock()


def get_matrix() -> tuple[list[int], numpy.ndarray]:
    # Ghép các vector thành mảng số sự kiện x 2 x 768. Phải gọi trong store_lock
    global event_matrix_cache
    if event_matrix_cache is None:
        id_list: list[int] = []
        vector_list: list[numpy.ndarray] = []
        event_id: int
        for event_id in vector_by_id:
            id_list.append(event_id)
            vector_list.append(vector_by_id[event_id])
        event_matrix: numpy.ndarray = numpy.array(vector_list, dtype=numpy.float32)
        event_matrix_cache = (id_list, event_matrix)
    return event_matrix_cache


def set_event_vector(event_id: int, event_vector: numpy.ndarray) -> None:
    # Thêm vector cho sự kiện mới, hoặc thay vector của sự kiện vừa sửa
    global event_matrix_cache
    with store_lock:
        vector_by_id[event_id] = event_vector
        event_matrix_cache = None


def remove_event_vector(event_id: int) -> None:
    # Xóa vector của sự kiện đã bị xóa khỏi DB
    global event_matrix_cache
    with store_lock:
        if event_id in vector_by_id:
            del vector_by_id[event_id]
            event_matrix_cache = None


def count_vectors() -> int:
    with store_lock:
        return len(vector_by_id)


def find_nearest_events(query_text: str, result_limit: int) -> dict[int, float]:
    # result_limit sự kiện có vector gần câu tìm kiếm nhất.
    # Trả về: dict {id sự kiện: độ giống cosine}, gần nhất đứng trước.
    # Gọi Gemini lỗi (mất mạng, hết lượt) thì trả về dict rỗng

    # --- Bước 1: nhờ Gemini đổi câu tìm kiếm thành vector ---
    try:
        query_vector: numpy.ndarray = convert_query_to_vector(query_text)
    except Exception as error:
        print("Tìm kiếm lỗi khi gọi Gemini embedding:", error)
        return {}

    # --- Bước 2: so với vector của mọi sự kiện ---
    with store_lock:
        if len(vector_by_id) == 0:
            return {}
        id_list: list[int]
        event_matrix: numpy.ndarray
        id_list, event_matrix = get_matrix()
    # vector đã chuẩn hóa độ dài 1 nên tích vô hướng chính là độ giống cosine
    # (matrix @ vector: nhân ma trận, ra độ giống của từng sự kiện)
    score_array: numpy.ndarray = event_matrix[:, SEARCH_ROW] @ query_vector  # độ giống của từng sự kiện
    # hàm thư viện numpy: argsort trả về vị trí xếp từ nhỏ đến lớn; đổi dấu điểm để xếp lớn trước
    position_list: numpy.ndarray = numpy.argsort(-score_array)

    score_by_event_id: dict[int, float] = {}
    event_position: int
    for event_position in position_list:
        if len(score_by_event_id) >= result_limit:
            break
        score_by_event_id[id_list[event_position]] = float(score_array[event_position])
    return score_by_event_id


def find_similar_events(
    seed_event_id_list: list[int], weight_list: list[float]
) -> dict[int, float]:
    # Điểm giống của TẤT CẢ sự kiện với 1 nhóm sự kiện gốc:
    #   điểm(X) = trung bình có trọng số (weight_list) của cosine(X, từng sự kiện gốc)
    # Sự kiện gốc chưa có vector (vừa tạo) thì bỏ qua.
    # Trả về: dict {id sự kiện: độ giống}, giống nhất đứng trước, không có chính các sự kiện gốc
    with store_lock:
        seed_vector_list: list[numpy.ndarray] = []
        seed_weight_list: list[float] = []
        seed_position: int
        for seed_position in range(len(seed_event_id_list)):
            seed_event_id: int = seed_event_id_list[seed_position]
            if seed_event_id in vector_by_id:
                seed_vector_list.append(vector_by_id[seed_event_id][SIMILAR_ROW])
                seed_weight_list.append(weight_list[seed_position])
        if len(seed_vector_list) == 0:
            return {}
        id_list: list[int]
        event_matrix: numpy.ndarray
        id_list, event_matrix = get_matrix()

    # Nhân ma trận 1 lần: hàng i, cột j = cosine(sự kiện i, gốc j), rồi lấy trung bình có trọng số
    # (seed_matrix.T: xoay ma trận gốc để mỗi cột là 1 sự kiện gốc)
    seed_matrix: numpy.ndarray = numpy.array(seed_vector_list, dtype=numpy.float32)
    similarity_matrix: numpy.ndarray = event_matrix[:, SIMILAR_ROW] @ seed_matrix.T
    weight_array: numpy.ndarray = numpy.array(seed_weight_list, dtype=numpy.float32)
    score_array: numpy.ndarray = similarity_matrix @ weight_array / weight_array.sum()
    # hàm thư viện numpy: argsort trả về vị trí xếp từ nhỏ đến lớn; đổi dấu điểm để xếp lớn trước
    position_list: numpy.ndarray = numpy.argsort(-score_array)

    score_by_event_id: dict[int, float] = {}
    event_position: int
    for event_position in position_list:
        event_id: int = id_list[event_position]
        if event_id in seed_event_id_list:
            continue
        score_by_event_id[event_id] = float(score_array[event_position])
    return score_by_event_id


def load_store() -> bool:
    # Đọc file vector. Trả về True nếu đọc được và đúng phiên bản, False nếu cần tạo lại từ đầu
    if os.path.exists(VECTOR_FILE) == False:
        return False
    saved_file: numpy.lib.npyio.NpzFile = numpy.load(
        VECTOR_FILE, allow_pickle=False
    )  # các mảng đã lưu: version, id_list, vectors
    is_old_file: bool = False
    if "version" not in saved_file.files:
        is_old_file = True
    elif str(saved_file["version"]) != VECTOR_VERSION:
        is_old_file = True
    if is_old_file:
        print("File vector được tạo bằng model hoặc cách ghép chữ khác, sẽ tạo lại toàn bộ vector")
        return False
    id_list: list[int] = saved_file["id_list"].tolist()
    row_number: int
    for row_number in range(len(id_list)):
        set_event_vector(id_list[row_number], saved_file["vectors"][row_number])
    return True


def save_store() -> None:
    # Ghi kho vector ra file (ghi file tạm rồi đổi tên, không bao giờ để lại file ghi dở)
    with store_lock:
        if len(vector_by_id) == 0:
            return
        id_list: list[int]
        event_matrix: numpy.ndarray
        id_list, event_matrix = get_matrix()
    temp_path: str = VECTOR_FILE + ".tmp.npz"
    numpy.savez(
        temp_path,
        id_list=numpy.array(id_list, dtype=numpy.int64),
        vectors=event_matrix,
        version=numpy.array(VECTOR_VERSION),
    )
    os.replace(temp_path, VECTOR_FILE)
