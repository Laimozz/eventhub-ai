# Thread nền (chạy trong process API, dùng chung 1 model embedding với API tìm kiếm):
# giữ cho vector của sự kiện luôn khớp với DB.
#
#   - Lần đầu chạy (chưa có file vector, hoặc vừa đổi model): mã hóa TẤT CẢ sự kiện.
#   - Sau đó cứ EVENT_SYNC_SECONDS giây: đọc bảng event_ai_sync_logs. Mỗi khi admin/nhà tổ chức thêm hoặc sửa
#     sự kiện (tên, mô tả, thể loại, địa điểm, khách mời, loại vé...), trigger của backend ghi 1 dòng PENDING.
#     Thread chỉ mã hóa lại đúng các sự kiện đó, cập nhật kho vector, rồi đánh dấu PROCESSED.

# thư viện chuẩn Python: time - đo thời gian
import time
# từ file: config.py - chu kỳ đồng bộ, số sự kiện tối đa mỗi lần, tên 2 model
from config import EVENT_SYNC_SECONDS, EVENT_SYNC_MAX_PER_ROUND, SEARCH_MODEL_NAME, RELATED_MODEL_NAME
# từ file: db.py - lấy nội dung sự kiện, đọc/đánh dấu log sửa sự kiện
from db import get_event_texts, get_pending_event_changes, mark_event_changes_done
# từ file: embedding.py - nạp model, mã hóa chữ bằng 1 model, ghép thông tin sự kiện thành chữ
from embedding import get_model, encode_texts, make_event_text
# từ file: vector_store.py - đọc/ghi kho vector, thêm/sửa/xóa vector, đếm số vector
from vector_store import load_store, save_store, upsert_vectors, remove_vectors, count_vectors


def encode_and_store_events(event_row_list):
    # Mã hóa danh sách sự kiện và đưa vào kho vector. Trả về list event_id đã mã hóa
    if len(event_row_list) == 0:
        return []

    text_list = []
    event_id_list = []
    for event_row in event_row_list:
        text_list.append(make_event_text(event_row))
        event_id_list.append(event_row["id"])

    # Mã hóa bằng 2 model: model tìm kiếm và model gợi ý liên quan (2 tên giống nhau thì chỉ mã hóa 1 lần)
    search_matrix = encode_texts(SEARCH_MODEL_NAME, text_list)
    if RELATED_MODEL_NAME == SEARCH_MODEL_NAME:
        related_matrix = search_matrix
    else:
        related_matrix = encode_texts(RELATED_MODEL_NAME, text_list)
    upsert_vectors(event_id_list, search_matrix, related_matrix)
    return event_id_list


def rebuild_all_vectors():
    # Mã hóa lại toàn bộ sự kiện (lần chạy đầu, hoặc vừa đổi model)
    start_time = time.time()
    # Đọc các dòng PENDING TRƯỚC khi mã hóa: mã hóa toàn bộ xong thì các dòng này cũng đã được xử lý
    change_list = get_pending_event_changes(1000000)
    event_row_list = get_event_texts(None)
    encode_and_store_events(event_row_list)
    save_store()
    mark_event_changes_done(change_list)
    print("Đã tạo vector cho", len(event_row_list), "sự kiện trong", round(time.time() - start_time, 1), "giây")


def prepare_vectors():
    # Nạp 2 model, đọc kho vector từ file. Chưa có file hoặc khác model thì mã hóa lại toàn bộ
    get_model(SEARCH_MODEL_NAME)
    get_model(RELATED_MODEL_NAME)
    if load_store() == False:
        rebuild_all_vectors()
    else:
        print("Đã đọc", count_vectors(), "vector sự kiện từ file")


def sync_changed_events():
    # Mã hóa lại các sự kiện vừa thêm/sửa (theo event_ai_sync_logs). Trả về số sự kiện đã xử lý
    change_list = get_pending_event_changes(EVENT_SYNC_MAX_PER_ROUND)
    if len(change_list) == 0:
        return 0

    # --- Bước 1: lấy nội dung mới nhất của các sự kiện cần mã hóa lại ---
    changed_id_list = []
    for change in change_list:
        changed_id_list.append(change["event_id"])
    event_row_list = get_event_texts(changed_id_list)

    # --- Bước 2: mã hóa và cập nhật kho vector ---
    encoded_id_list = encode_and_store_events(event_row_list)

    # Sự kiện có dòng log nhưng không còn trong DB (đã xóa) thì xóa luôn vector
    deleted_id_list = []
    for event_id in changed_id_list:
        if event_id not in encoded_id_list:
            deleted_id_list.append(event_id)
    if len(deleted_id_list) > 0:
        remove_vectors(deleted_id_list)

    # --- Bước 3: lưu file vector rồi mới đánh dấu đã xử lý (tắt giữa chừng thì lần sau làm lại, không mất) ---
    save_store()
    mark_event_changes_done(change_list)
    print("Đã cập nhật vector cho", len(encoded_id_list), "sự kiện vừa thêm/sửa, xóa", len(deleted_id_list), "vector")
    return len(change_list)


def event_vector_loop(stop_event):
    # Việc của thread: chuẩn bị kho vector rồi đồng bộ liên tục tới khi API tắt
    while stop_event.is_set() == False:
        try:
            # Kho vector còn rỗng (mới khởi động, hoặc lần trước chuẩn bị bị lỗi) thì chuẩn bị trước
            if count_vectors() == 0:
                prepare_vectors()
            sync_changed_events()
        except Exception as error:
            # Lỗi DB tạm thời thì không để thread chết, lần sau thử lại
            print("Lỗi khi đồng bộ vector sự kiện:", error, "- sẽ thử lại")
        # hàm thư viện threading (qua stop_event): chờ EVENT_SYNC_SECONDS giây hoặc dừng ngay khi API tắt
        stop_event.wait(EVENT_SYNC_SECONDS)
