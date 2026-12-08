# Nghiệp vụ giữ cho vector của sự kiện luôn khớp với DB, theo kiểu "đọc hộp thư định kỳ":
#   - Hộp thư là bảng event_ai_sync_logs: admin/nhà tổ chức thêm hoặc sửa sự kiện thì
#     trigger của backend bỏ vào 1 thư chưa đọc (PENDING).
#   - Cứ EVENT_SYNC_SECONDS giây: lấy các thư chưa đọc -> tạo lại vector của sự kiện trong thư
#     -> đánh dấu đã đọc.
#   - Lần đầu chạy (chưa có file vector, hoặc vừa đổi model): tạo vector cho TẤT CẢ sự kiện.
#
# Tầng SQL ở repositories/event_repository.py, tầng lưu vector ở ai/vector_store.py,
# file này chỉ ghép các bước lại.

# thư viện chuẩn Python: time - đo thời gian
import time

# từ file: config.py - tên 2 model
from config import SEARCH_MODEL_NAME, RELATED_MODEL_NAME

# từ file: repositories/event_repository.py - lấy nội dung sự kiện,
# lấy thư chưa đọc, đánh dấu đã đọc, đếm thư chưa đọc
from repositories.event_repository import (
    get_all_event_texts,
    get_event_text,
    get_unread_event_changes,
    mark_event_change_read,
    count_unread_event_changes,
)

# từ file: ai/embedding.py - đổi chữ thành vector, ghép thông tin sự kiện thành chữ
from ai.embedding import convert_text_to_vector, make_event_text

# từ file: ai/vector_store.py - thêm/xóa vector, đếm số vector, đọc/ghi file vector
from ai.vector_store import (
    set_event_vector,
    remove_event_vector,
    count_vectors,
    load_store,
    save_store,
)

# ====== Hằng số chỉ dùng trong file này ======
# Cứ bấy nhiêu giây đọc "hộp thư" event_ai_sync_logs 1 lần
# (admin/nhà tổ chức thêm hoặc sửa sự kiện thì có thư mới)
EVENT_SYNC_SECONDS = 5
# mỗi lần đọc tối đa bấy nhiêu thư chưa đọc (sự kiện cần tạo lại vector)
EVENT_SYNC_MAX_PER_ROUND = 200


def update_event_vector(event_row):
    # Đổi nội dung 1 sự kiện thành vector (2 model) và lưu vào kho vector
    text = make_event_text(event_row)
    set_event_vector("search", event_row["id"], convert_text_to_vector(text, SEARCH_MODEL_NAME))
    set_event_vector("related", event_row["id"], convert_text_to_vector(text, RELATED_MODEL_NAME))


def create_all_event_vectors():
    # Tạo vector cho tất cả sự kiện (lần chạy đầu, hoặc vừa đổi model)
    start_time = time.time()
    event_row_list = get_all_event_texts()
    for event_row in event_row_list:
        update_event_vector(event_row)
    save_store()
    print(
        "Đã tạo vector cho",
        len(event_row_list),
        "sự kiện trong",
        round(time.time() - start_time, 1),
        "giây",
    )


def read_unread_event_changes():
    # Đọc hộp thư: tạo lại vector cho các sự kiện vừa thêm/sửa,
    # rồi đánh dấu thư đã đọc. Trả về số thư đã đọc

    # --- Bước 1: lấy các thư chưa đọc ---
    change_list = get_unread_event_changes(EVENT_SYNC_MAX_PER_ROUND)
    if len(change_list) == 0:
        return 0

    # --- Bước 2: tạo lại vector cho sự kiện trong từng thư
    # (sự kiện đã bị xóa khỏi DB thì xóa vector) ---
    for change in change_list:
        event_row = get_event_text(change["event_id"])
        if event_row is None:
            remove_event_vector(change["event_id"])
        else:
            update_event_vector(event_row)

    # --- Bước 3: lưu file vector rồi mới đánh dấu đã đọc
    # (tắt giữa chừng thì thư vẫn chưa đọc, lần sau làm lại) ---
    save_store()
    for change in change_list:
        mark_event_change_read(change["event_id"], change["updated_at"])
    print("Đã đọc", len(change_list), "thư, cập nhật vector của các sự kiện vừa thêm/sửa")
    return len(change_list)


def get_vector_status():
    # Số sự kiện đã có vector và số thư chưa đọc (sự kiện đang chờ tạo lại vector)
    return {"vector_count": count_vectors(), "unread_change_count": count_unread_event_changes()}


def event_vector_loop(stop_event):
    # Việc của thread nền: chuẩn bị kho vector,
    # rồi cứ EVENT_SYNC_SECONDS giây đọc hộp thư 1 lần tới khi API tắt
    while stop_event.is_set() == False:
        try:
            # Kho vector còn rỗng: đọc từ file, chưa có file (hoặc khác model) thì tạo lại tất cả
            if count_vectors() == 0 and load_store() == False:
                create_all_event_vectors()
            read_unread_event_changes()
        except Exception as error:
            # Lỗi DB tạm thời thì không để thread chết, lần sau thử lại
            print("Lỗi khi cập nhật vector sự kiện:", error, "- sẽ thử lại")
        # hàm thư viện threading (qua stop_event):
        # chờ EVENT_SYNC_SECONDS giây hoặc dừng ngay khi API tắt
        stop_event.wait(EVENT_SYNC_SECONDS)
