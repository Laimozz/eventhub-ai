# Model embedding: đổi chữ thành vector. Mỗi model chỉ được nạp 1 lần (mỗi model khoảng 0.5GB RAM).
# Có 2 model: SEARCH_MODEL_NAME cho tìm kiếm,
# RELATED_MODEL_NAME cho gợi ý liên quan (xem config.py).
# Vector luôn được chuẩn hóa độ dài = 1, nên độ giống cosine = tích vô hướng của 2 vector.
#
# Chỉ có 1 hàm để dùng: convert_text_to_vector(text, model_name).
# Mọi chỗ cần vector (câu tìm kiếm, nội dung sự kiện)
# đều gọi hàm này.

# thư viện chuẩn Python: threading - khóa để 2 thread không nạp model cùng lúc
import threading

# thư viện chuẩn Python: functools - lru_cache nhớ kết quả của các câu chữ vừa đổi gần đây
import functools


# ====== Hằng số chỉ dùng trong file này ======
# Đổi chữ thành vector thì nhớ bấy nhiêu đoạn chữ gần đây
# (câu tìm kiếm hay gặp không phải chạy model lại)
TEXT_VECTOR_CACHE_SIZE = 1024

model_by_name = {}
# hàm thư viện threading: tạo khóa
model_lock = threading.Lock()


def get_prefix(model_name):
    # Model họ e5 cần chữ "query: " phía trước.
    # Hướng dẫn của e5: so 2 thứ cùng loại thì dùng "query: " cho cả 2 phía
    # (đo trên e2e_test/embedding_models/ cũng tốt hơn "passage: ").
    # Model khác (MiniLM...) không cần tiền tố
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


@functools.lru_cache(maxsize=TEXT_VECTOR_CACHE_SIZE)
def convert_text_to_vector(text, model_name):
    # Đổi 1 đoạn chữ thành 1 vector bằng model model_name.
    # Chữ nào vừa đổi rồi (ví dụ câu tìm kiếm hay gặp) thì lấy luôn từ bộ nhớ
    # (lru_cache), không chạy model lại
    model = get_model(model_name)
    # hàm thư viện sentence-transformers: đổi chữ thành vector, chuẩn hóa độ dài vector = 1
    return model.encode(
        get_prefix(model_name) + text,
        normalize_embeddings=True,
        convert_to_numpy=True,
        show_progress_bar=False,
    )


def make_event_text(event_row):
    # Ghép NỘI DUNG sự kiện thành 1 đoạn chữ để đổi thành vector: tên, thể loại, khách mời, mô tả.
    # Không đưa thành phố, địa chỉ, nhà tổ chức vào:
    # các thông tin này giống nhau giữa nhiều sự kiện nên lấn át nội dung
    # (đo trên e2e_test/embedding_models/:
    # có địa điểm thì 55.5% sự kiện "liên quan" chỉ là cùng thành phố, bỏ đi còn 35.2%,
    # và tỷ lệ cùng thể loại tăng từ 60.0% lên 72.6%).
    # Tìm theo thành phố vẫn được nhờ phần từ khóa của /search.
    # Tên thể loại chỉ là chữ giúp model hiểu ngữ cảnh, KHÔNG có luật "cùng thể loại thì gợi ý".
    part_list = [event_row["name"], "Thể loại: " + str(event_row["category_name"])]
    if event_row["guests"] is not None:
        part_list.append("Khách mời: " + event_row["guests"])
    if event_row["description"] is not None:
        part_list.append(event_row["description"])
    return ". ".join(part_list)
