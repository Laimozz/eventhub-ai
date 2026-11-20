# Kho vector sự kiện: nằm trên RAM (ma trận numpy), lưu thêm ra file .npz để khởi động lại không phải mã hóa lại.
# Vài nghìn sự kiện x 768 chiều chỉ khoảng 10-20MB, so với tất cả bằng 1 phép nhân ma trận mất dưới 1ms,
# nên không cần cơ sở dữ liệu vector riêng (ChromaDB, pgvector chỉ đáng dùng khi có hàng triệu vector).
#
# Có 2 ma trận:
#   - matrix   : vector gốc của model, dùng cho TÌM KIẾM (so câu tìm kiếm với sự kiện)
#   - centered : vector gốc trừ đi vector trung bình của tất cả sự kiện rồi chuẩn hóa lại (mean-centering),
#                dùng cho GỢI Ý LIÊN QUAN (so sự kiện với sự kiện).
# Vì sao cần centered: các sự kiện viết theo cùng 1 khuôn ("... 2026", "đại nhạc hội", "quy tụ...") nên vector nào
# cũng có 1 phần chung rất lớn, cosine giữa mọi cặp sự kiện đều sát nhau (e5-small: 0.78 đến 0.95). Trừ phần chung
# đi thì chỉ còn phần khác biệt về nội dung (ý tưởng "All-but-the-Top", Mu & Viswanath, ICLR 2018).
# Đo trên evaluation/: tỷ lệ 5 sự kiện giống nhất cùng thể loại tăng từ 72.6% lên 75.2%.

# thư viện: numpy - ma trận vector, nhân ma trận
import numpy
# thư viện chuẩn Python: threading - khóa để thread cập nhật vector và API tìm kiếm không đụng nhau
import threading
# thư viện chuẩn Python: os - kiểm tra file, đổi tên file
import os
# từ file: config.py - đường dẫn file vector, tên model, tiền tố trước chữ
from config import VECTOR_FILE, EMBEDDING_MODEL_NAME, EMBEDDING_PREFIX

# Vector chỉ dùng lại được nếu tạo bằng đúng model và đúng tiền tố, nên lưu cả 2 vào file để kiểm tra
# EVENT_TEXT_VERSION: tăng lên mỗi khi đổi cách ghép chữ trong embedding.make_event_text
EVENT_TEXT_VERSION = "2"
VECTOR_VERSION = EMBEDDING_MODEL_NAME + "|" + EMBEDDING_PREFIX + "|" + EVENT_TEXT_VERSION

store = {"id_list": [], "matrix": None, "centered": None, "row_by_id": {}}
# hàm thư viện threading: tạo khóa
store_lock = threading.Lock()


def rebuild_row_index():
    # Tạo lại bảng tra: event_id -> số thứ tự hàng trong ma trận (gọi khi đang giữ khóa)
    row_by_id = {}
    for row_number in range(len(store["id_list"])):
        row_by_id[store["id_list"][row_number]] = row_number
    store["row_by_id"] = row_by_id


def rebuild_centered():
    # Tính lại ma trận đã trừ trung bình (gọi khi đang giữ khóa, mỗi lần kho vector thay đổi).
    # Vector trung bình phụ thuộc vào tất cả sự kiện, nên thêm/sửa/xóa 1 sự kiện cũng phải tính lại cả ma trận
    # (vài nghìn sự kiện chỉ mất vài ms)
    if store["matrix"] is None or len(store["id_list"]) == 0:
        store["centered"] = None
        return
    # hàm thư viện numpy: trung bình theo từng cột = vector trung bình của mọi sự kiện
    mean_vector = store["matrix"].mean(axis=0)
    centered = store["matrix"] - mean_vector
    # hàm thư viện numpy: độ dài của từng hàng, để chuẩn hóa lại về độ dài 1
    length_array = numpy.linalg.norm(centered, axis=1, keepdims=True)
    length_array[length_array == 0] = 1.0
    store["centered"] = centered / length_array


def load_store():
    # Đọc file vector. Trả về True nếu đọc được và đúng model đang dùng, False nếu cần tạo lại từ đầu
    if os.path.exists(VECTOR_FILE) == False:
        return False

    # hàm thư viện numpy: đọc file .npz
    data = numpy.load(VECTOR_FILE, allow_pickle=False)
    if str(data["model_name"]) != VECTOR_VERSION:
        print("File vector được tạo bằng model hoặc tiền tố khác, sẽ tạo lại toàn bộ vector")
        return False

    with store_lock:
        store["id_list"] = data["id_list"].tolist()
        store["matrix"] = data["matrix"]
        rebuild_row_index()
        rebuild_centered()
    return True


def save_store():
    # Ghi kho vector ra file (ghi file tạm rồi đổi tên, không bao giờ để lại file ghi dở)
    with store_lock:
        if store["matrix"] is None:
            return
        id_array = numpy.array(store["id_list"], dtype=numpy.int64)
        matrix = store["matrix"]

    temp_path = VECTOR_FILE + ".tmp.npz"
    # hàm thư viện numpy: ghi nhiều mảng vào 1 file .npz
    numpy.savez(temp_path, id_list=id_array, matrix=matrix, model_name=numpy.array(VECTOR_VERSION))
    # hàm thư viện os: thay file cũ bằng file mới trong 1 bước
    os.replace(temp_path, VECTOR_FILE)


def upsert_vectors(event_id_list, vector_matrix):
    # Thêm vector của sự kiện mới, hoặc thay vector của sự kiện vừa sửa
    with store_lock:
        if store["matrix"] is None:
            store["id_list"] = list(event_id_list)
            store["matrix"] = vector_matrix.astype(numpy.float32)
            rebuild_row_index()
            rebuild_centered()
            return

        # --- Giai đoạn 1: chia ra sự kiện đã có vector (thay) và sự kiện mới (thêm) ---
        new_id_list = []
        new_row_list = []
        for index in range(len(event_id_list)):
            event_id = event_id_list[index]
            if event_id in store["row_by_id"]:
                store["matrix"][store["row_by_id"][event_id]] = vector_matrix[index]
            else:
                new_id_list.append(event_id)
                new_row_list.append(vector_matrix[index])

        # --- Giai đoạn 2: nối các vector mới vào cuối ma trận ---
        if len(new_id_list) > 0:
            # hàm thư viện numpy: nối thêm hàng vào ma trận
            store["matrix"] = numpy.vstack([store["matrix"], numpy.array(new_row_list, dtype=numpy.float32)])
            store["id_list"] = store["id_list"] + new_id_list
            rebuild_row_index()
        rebuild_centered()


def remove_vectors(event_id_list):
    # Xóa vector của các sự kiện không còn trong DB
    with store_lock:
        keep_row_list = []
        keep_id_list = []
        for row_number in range(len(store["id_list"])):
            if store["id_list"][row_number] not in event_id_list:
                keep_row_list.append(row_number)
                keep_id_list.append(store["id_list"][row_number])
        if store["matrix"] is not None:
            store["matrix"] = store["matrix"][keep_row_list]
        store["id_list"] = keep_id_list
        rebuild_row_index()
        rebuild_centered()


def get_vector(event_id):
    # Lấy vector của 1 sự kiện, chưa có thì trả về None
    with store_lock:
        if event_id not in store["row_by_id"]:
            return None
        return store["matrix"][store["row_by_id"][event_id]].copy()


def get_centered_vector(event_id):
    # Lấy vector đã trừ trung bình của 1 sự kiện (dùng để tìm sự kiện liên quan), chưa có thì trả về None
    with store_lock:
        if event_id not in store["row_by_id"] or store["centered"] is None:
            return None
        return store["centered"][store["row_by_id"][event_id]].copy()


def find_similar(query_vector, top_n):
    # TÌM KIẾM: so vector câu tìm kiếm với vector gốc của mọi sự kiện.
    # Trả về [[độ giống cosine, event_id], ...] giống nhất đứng trước
    return find_in_matrix("matrix", query_vector, top_n)


def find_similar_events(centered_vector, top_n):
    # GỢI Ý LIÊN QUAN: so vector (đã trừ trung bình) của 1 sự kiện với vector đã trừ trung bình của mọi sự kiện.
    # Trả về [[độ giống cosine, event_id], ...] giống nhất đứng trước
    return find_in_matrix("centered", centered_vector, top_n)


def find_in_matrix(matrix_name, vector, top_n):
    # So 1 vector với 1 trong 2 ma trận ("matrix" hoặc "centered"), lấy top_n sự kiện giống nhất
    with store_lock:
        if store[matrix_name] is None:
            return []
        # hàm thư viện numpy: nhân ma trận (vector đã chuẩn hóa nên kết quả chính là độ giống cosine)
        similarity_array = store[matrix_name] @ vector
        id_list = store["id_list"]

    # hàm thư viện numpy: lấy vị trí các phần tử xếp từ lớn tới nhỏ
    order = numpy.argsort(-similarity_array)
    result_list = []
    for position in order[:top_n]:
        result_list.append([float(similarity_array[position]), id_list[position]])
    return result_list


def count_vectors():
    # Số sự kiện đang có vector
    with store_lock:
        return len(store["id_list"])
