# Model embedding: đổi chữ thành vector. Model chỉ được nạp 1 lần (khá nặng, khoảng 1GB RAM).
# Vector luôn được chuẩn hóa độ dài = 1, nên độ giống cosine = tích vô hướng của 2 vector.

# thư viện chuẩn Python: threading - khóa để 2 thread không nạp model cùng lúc
import threading
# thư viện chuẩn Python: functools - lru_cache nhớ kết quả mã hóa của các câu tìm kiếm gần đây
import functools
# từ file: config.py - tên model, tiền tố trước chữ, cỡ lô, số câu tìm kiếm được nhớ
from config import EMBEDDING_MODEL_NAME, EMBEDDING_PREFIX, EMBEDDING_BATCH_SIZE, SEARCH_CACHE_SIZE

model_holder = {"model": None}
# hàm thư viện threading: tạo khóa
model_lock = threading.Lock()


def get_model():
    # Nạp model ở lần gọi đầu tiên, các lần sau dùng lại
    with model_lock:
        if model_holder["model"] is None:
            # Import ở đây (không để đầu file) vì thư viện này nạp rất lâu, chỉ nạp khi thật sự cần
            # thư viện: sentence-transformers - chạy model embedding
            from sentence_transformers import SentenceTransformer
            print("Đang nạp model embedding", EMBEDDING_MODEL_NAME, "...")
            # hàm thư viện sentence-transformers: nạp model (lần đầu sẽ tự tải từ Hugging Face)
            model_holder["model"] = SentenceTransformer(EMBEDDING_MODEL_NAME, device="cpu")
            print("Đã nạp xong model embedding")
    return model_holder["model"]


def encode_passages(text_list):
    # Mã hóa nội dung sự kiện thành ma trận vector (mỗi hàng là 1 sự kiện)
    prefixed_list = []
    for text in text_list:
        prefixed_list.append(EMBEDDING_PREFIX + text)

    model = get_model()
    # hàm thư viện sentence-transformers: mã hóa theo lô, chuẩn hóa độ dài vector = 1
    return model.encode(prefixed_list, batch_size=EMBEDDING_BATCH_SIZE, normalize_embeddings=True,
                        convert_to_numpy=True, show_progress_bar=False)


@functools.lru_cache(maxsize=SEARCH_CACHE_SIZE)
def encode_query(query_text):
    # Mã hóa 1 câu tìm kiếm thành 1 vector. Câu nào tìm lại thì lấy luôn từ bộ nhớ (lru_cache), không mã hóa lại
    model = get_model()
    # hàm thư viện sentence-transformers: mã hóa 1 câu, chuẩn hóa độ dài vector = 1
    vector_list = model.encode([EMBEDDING_PREFIX + query_text], normalize_embeddings=True,
                               convert_to_numpy=True, show_progress_bar=False)
    return vector_list[0]


def make_event_text(event_row):
    # Ghép NỘI DUNG sự kiện thành 1 đoạn chữ để mã hóa: tên, thể loại, khách mời, mô tả.
    # Không đưa thành phố, địa chỉ, nhà tổ chức vào: các thông tin này giống nhau giữa nhiều sự kiện nên lấn át nội dung
    # (đo trên evaluation/: có địa điểm thì 55.5% sự kiện "liên quan" chỉ là cùng thành phố, bỏ đi còn 35.2%,
    # và tỷ lệ cùng thể loại tăng từ 60.0% lên 72.6%). Tìm theo thành phố vẫn được nhờ phần từ khóa của /search.
    # Tên thể loại chỉ là chữ giúp model hiểu ngữ cảnh, KHÔNG có luật "cùng thể loại thì gợi ý".
    part_list = [
        event_row["name"],
        "Thể loại: " + str(event_row["category_name"]),
    ]
    if event_row["guests"] is not None:
        part_list.append("Khách mời: " + event_row["guests"])
    if event_row["description"] is not None:
        part_list.append(event_row["description"])
    return ". ".join(part_list)
