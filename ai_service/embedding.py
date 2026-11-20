# Model embedding: đổi chữ thành vector. Mỗi model chỉ được nạp 1 lần (mỗi model khoảng 0.5GB RAM).
# Có 2 model: SEARCH_MODEL_NAME cho tìm kiếm, RELATED_MODEL_NAME cho gợi ý liên quan (xem config.py).
# Vector luôn được chuẩn hóa độ dài = 1, nên độ giống cosine = tích vô hướng của 2 vector.

# thư viện chuẩn Python: threading - khóa để 2 thread không nạp model cùng lúc
import threading
# thư viện chuẩn Python: functools - lru_cache nhớ kết quả mã hóa của các câu tìm kiếm gần đây
import functools
# từ file: config.py - tên 2 model, cỡ lô, số câu tìm kiếm được nhớ
from config import SEARCH_MODEL_NAME, EMBEDDING_BATCH_SIZE, SEARCH_CACHE_SIZE

model_by_name = {}
# hàm thư viện threading: tạo khóa
model_lock = threading.Lock()


def get_prefix(model_name):
    # Model họ e5 cần chữ "query: " phía trước (hướng dẫn của e5: so 2 thứ cùng loại thì dùng "query: " cho cả 2 phía;
    # đo trên e2e_test/embedding_models/ cũng tốt hơn "passage: "). Model khác (MiniLM, bge-m3...) không cần tiền tố
    if "e5" in model_name:
        return "query: "
    return ""


def get_model(model_name):
    # Nạp model ở lần gọi đầu tiên, các lần sau dùng lại
    with model_lock:
        if model_name not in model_by_name:
            # Import ở đây (không để đầu file) vì thư viện này nạp rất lâu, chỉ nạp khi thật sự cần
            # thư viện: sentence-transformers - chạy model embedding
            from sentence_transformers import SentenceTransformer
            print("Đang nạp model embedding", model_name, "...")
            # hàm thư viện sentence-transformers: nạp model (lần đầu sẽ tự tải từ Hugging Face)
            model_by_name[model_name] = SentenceTransformer(model_name, device="cpu")
            print("Đã nạp xong model embedding", model_name)
    return model_by_name[model_name]


def encode_texts(model_name, text_list):
    # Mã hóa danh sách chữ (nội dung sự kiện) bằng 1 model thành ma trận vector (mỗi hàng là 1 sự kiện)
    prefix = get_prefix(model_name)
    prefixed_list = []
    for text in text_list:
        prefixed_list.append(prefix + text)

    model = get_model(model_name)
    # hàm thư viện sentence-transformers: mã hóa theo lô, chuẩn hóa độ dài vector = 1
    return model.encode(prefixed_list, batch_size=EMBEDDING_BATCH_SIZE, normalize_embeddings=True,
                        convert_to_numpy=True, show_progress_bar=False)


@functools.lru_cache(maxsize=SEARCH_CACHE_SIZE)
def encode_query(query_text):
    # Mã hóa 1 câu tìm kiếm bằng model tìm kiếm thành 1 vector.
    # Câu nào tìm lại thì lấy luôn từ bộ nhớ (lru_cache), không mã hóa lại
    model = get_model(SEARCH_MODEL_NAME)
    # hàm thư viện sentence-transformers: mã hóa 1 câu, chuẩn hóa độ dài vector = 1
    vector_list = model.encode([get_prefix(SEARCH_MODEL_NAME) + query_text], normalize_embeddings=True,
                               convert_to_numpy=True, show_progress_bar=False)
    return vector_list[0]


def make_event_text(event_row):
    # Ghép NỘI DUNG sự kiện thành 1 đoạn chữ để mã hóa: tên, thể loại, khách mời, mô tả.
    # Không đưa thành phố, địa chỉ, nhà tổ chức vào: các thông tin này giống nhau giữa nhiều sự kiện nên lấn át nội dung
    # (đo trên e2e_test/embedding_models/: có địa điểm thì 55.5% sự kiện "liên quan" chỉ là cùng thành phố, bỏ đi còn 35.2%,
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
