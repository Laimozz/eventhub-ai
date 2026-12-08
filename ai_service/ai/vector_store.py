# Kho vector sự kiện (tầng lưu trữ, giống tầng SQL nhưng cho vector):
# nằm trên RAM, lưu thêm ra file .npz
# để khởi động lại không phải tạo lại. Vài nghìn sự kiện x 384 chiều chỉ vài MB,
# tìm gần nhất bằng 1 phép nhân ma trận
# mất dưới 1ms, nên không cần cơ sở dữ liệu vector riêng
# (ChromaDB, pgvector chỉ đáng dùng khi có hàng triệu vector).
#
# Có 2 "không gian vector", mỗi không gian là 1 dict event_id -> vector:
#   - "search"  : vector của model tìm kiếm (SEARCH_MODEL_NAME), so câu tìm kiếm với sự kiện
#   - "related" : vector của model gợi ý liên quan (RELATED_MODEL_NAME), so sự kiện với sự kiện
#
# Các hàm: set_event_vector, remove_event_vector,
# get_event_vector, find_nearest_events, get_similarity_to_events, count_vectors,
#          load_store, save_store

# thư viện: numpy - ma trận vector, nhân ma trận
import numpy

# thư viện chuẩn Python: threading - khóa để thread cập nhật vector và API tìm kiếm không đụng nhau
import threading

# thư viện chuẩn Python: os - kiểm tra file, đổi tên file
import os

# từ file: config.py - tên 2 model, thư mục vector
from config import SEARCH_MODEL_NAME, RELATED_MODEL_NAME, VECTOR_FOLDER

# ====== Hằng số chỉ dùng trong file này ======
VECTOR_FILE = os.path.join(VECTOR_FOLDER, "event_vectors.npz")

# Vector chỉ dùng lại được nếu tạo bằng đúng 2 model và đúng cách ghép chữ,
# nên lưu vào file để kiểm tra.
# EVENT_TEXT_VERSION: tăng lên mỗi khi đổi cách ghép chữ
# (embedding.make_event_text) hoặc tiền tố (embedding.get_prefix)
EVENT_TEXT_VERSION = "4"
VECTOR_VERSION = SEARCH_MODEL_NAME + "|" + RELATED_MODEL_NAME + "|" + EVENT_TEXT_VERSION
SPACE_NAME_LIST = ["search", "related"]

# vector_by_id: event_id -> vector của từng không gian
store = {"search": {}, "related": {}}
# Ma trận ghép từ các vector để tìm cho nhanh.
# Kho thay đổi thì ma trận cũ bị bỏ (None), lần tìm sau ghép lại
matrix_cache = {"search": None, "related": None}
# hàm thư viện threading: tạo khóa
store_lock = threading.Lock()


def set_event_vector(space_name, event_id, vector):
    # Thêm vector cho sự kiện mới, hoặc thay vector của sự kiện vừa sửa
    with store_lock:
        store[space_name][event_id] = vector
        matrix_cache[space_name] = None


def remove_event_vector(event_id):
    # Xóa vector của 1 sự kiện ở cả 2 không gian (sự kiện đã bị xóa khỏi DB)
    with store_lock:
        for space_name in SPACE_NAME_LIST:
            if event_id in store[space_name]:
                del store[space_name][event_id]
                matrix_cache[space_name] = None


def get_event_vector(space_name, event_id):
    # Lấy vector của 1 sự kiện, chưa có thì None
    with store_lock:
        return store[space_name].get(event_id)


def find_nearest_events(space_name, vector, top_n):
    # Tìm top_n sự kiện có vector gần vector cho trước nhất.
    # Trả về [[độ giống cosine, event_id], ...], gần nhất trước
    with store_lock:
        if len(store[space_name]) == 0:
            return []
        if matrix_cache[space_name] is None:
            id_list = list(store[space_name].keys())
            row_list = []
            for event_id in id_list:
                row_list.append(store[space_name][event_id])
            # hàm thư viện numpy: ghép các vector thành 1 ma trận (mỗi hàng là 1 sự kiện)
            matrix_cache[space_name] = [id_list, numpy.array(row_list, dtype=numpy.float32)]
        id_list = matrix_cache[space_name][0]
        matrix = matrix_cache[space_name][1]

    # hàm thư viện numpy: nhân ma trận
    # (vector đã chuẩn hóa độ dài 1 nên kết quả chính là độ giống cosine)
    similarity_array = matrix @ vector
    # hàm thư viện numpy: lấy vị trí các phần tử xếp từ lớn tới nhỏ
    order = numpy.argsort(-similarity_array)
    result_list = []
    for position in order[:top_n]:
        result_list.append([float(similarity_array[position]), id_list[position]])
    return result_list


def get_similarity_to_events(space_name, seed_event_id_list, weight_list):
    # Điểm giống của TẤT CẢ sự kiện với 1 nhóm sự kiện gốc (mục "Gợi ý cho bạn"):
    #   điểm(X) = trung bình có trọng số (weight_list) của cosine(X, từng sự kiện gốc)
    # Tính bằng 1 lần nhân ma trận (mọi sự kiện x các gốc).
    # Sự kiện gốc chưa có vector (vừa tạo) thì bỏ qua.
    # Trả về [[điểm, event_id], ...] giống nhất trước (có cả các sự kiện gốc), không có gốc nào thì []
    with store_lock:
        seed_vector_list = []
        seed_weight_list = []
        for index in range(len(seed_event_id_list)):
            seed_vector = store[space_name].get(seed_event_id_list[index])
            if seed_vector is not None:
                seed_vector_list.append(seed_vector)
                seed_weight_list.append(weight_list[index])
        if len(seed_vector_list) == 0 or len(store[space_name]) == 0:
            return []
        if matrix_cache[space_name] is None:
            id_list = list(store[space_name].keys())
            row_list = [store[space_name][event_id] for event_id in id_list]
            matrix_cache[space_name] = [id_list, numpy.array(row_list, dtype=numpy.float32)]
        id_list = matrix_cache[space_name][0]
        matrix = matrix_cache[space_name][1]

    # hàm thư viện numpy: ghép các vector gốc thành ma trận (mỗi cột 1 gốc) rồi nhân ma trận
    # -> hàng i, cột j = cosine(sự kiện id_list[i], gốc j)
    similarity_matrix = matrix @ numpy.array(seed_vector_list, dtype=numpy.float32).T
    weight_array = numpy.array(seed_weight_list, dtype=numpy.float32)
    score_array = similarity_matrix @ weight_array / weight_array.sum()
    result_list = []
    for position in numpy.argsort(-score_array):
        result_list.append([float(score_array[position]), id_list[position]])
    return result_list


def count_vectors():
    # Số sự kiện đang có vector
    with store_lock:
        return len(store["search"])


def load_store():
    # Đọc file vector. Trả về True nếu đọc được và đúng model đang dùng,
    # False nếu cần tạo lại từ đầu
    if os.path.exists(VECTOR_FILE) == False:
        return False

    # hàm thư viện numpy: đọc file .npz
    data = numpy.load(VECTOR_FILE, allow_pickle=False)
    if str(data["model_name"]) != VECTOR_VERSION:
        print("File vector được tạo bằng model hoặc cách ghép chữ khác, sẽ tạo lại toàn bộ vector")
        return False

    id_list = data["id_list"].tolist()
    for space_name in SPACE_NAME_LIST:
        matrix = data[space_name]
        for row_number in range(len(id_list)):
            set_event_vector(space_name, id_list[row_number], matrix[row_number])
    return True


def save_store():
    # Ghi kho vector ra file (ghi file tạm rồi đổi tên, không bao giờ để lại file ghi dở)
    with store_lock:
        id_list = list(store["search"].keys())
        if len(id_list) == 0:
            return
        matrix_by_space = {}
        for space_name in SPACE_NAME_LIST:
            row_list = []
            for event_id in id_list:
                row_list.append(store[space_name][event_id])
            matrix_by_space[space_name] = numpy.array(row_list, dtype=numpy.float32)

    temp_path = VECTOR_FILE + ".tmp.npz"
    # hàm thư viện numpy: ghi nhiều mảng vào 1 file .npz
    numpy.savez(
        temp_path,
        id_list=numpy.array(id_list, dtype=numpy.int64),
        search=matrix_by_space["search"],
        related=matrix_by_space["related"],
        model_name=numpy.array(VECTOR_VERSION),
    )
    # hàm thư viện os: thay file cũ bằng file mới trong 1 bước
    os.replace(temp_path, VECTOR_FILE)
