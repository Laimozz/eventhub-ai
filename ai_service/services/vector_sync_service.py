# Nghiệp vụ giữ cho vector của sự kiện luôn khớp với DB, theo kiểu "đọc hộp thư định kỳ":
#   - Hộp thư là bảng event_ai_sync_logs: tạo / sửa / duyệt / từ chối / hủy sự kiện thì
#     backend (AiOutboxService.logEventOutbox) bỏ vào 1 thư chưa đọc (PENDING).
#   - Cứ EVENT_SYNC_SECONDS giây: lấy các thư chưa đọc -> tạo lại vector của sự kiện trong thư
#     -> đánh dấu đã đọc.
#   - Lần đầu chạy (chưa có file vector, hoặc vừa đổi model): tạo vector cho TẤT CẢ sự kiện.
# Vector tạo bằng Gemini embedding (ai/gemini_embedding.py), mỗi lần gửi nhiều sự kiện 1 lúc.
#
# Tầng SQL ở repositories/recommendation_event_repository.py, tầng lưu vector ở ai/event_vector_store.py,
# file này chỉ ghép các bước lại.

# thư viện chuẩn Python: time - đo thời gian
import time

# thư viện chuẩn Python: threading - cờ dừng thread (threading.Event)
import threading

# thư viện: numpy - kiểu vector (numpy.ndarray)
import numpy

# từ file: repositories/recommendation_event_repository.py - lấy nội dung sự kiện,
# lấy thư chưa đọc, đánh dấu đã đọc, đếm thư chưa đọc
from repositories.recommendation_event_repository import (
    get_all_event_texts,
    get_event_text,
    get_unread_event_changes,
    mark_event_change_read,
    count_unread_event_changes,
)

# từ file: ai/gemini_embedding.py - ghép thông tin sự kiện thành chữ, đổi chữ thành vector
from ai.gemini_embedding import (
    make_search_text,
    make_similar_text,
    convert_events_to_vectors,
)

# từ file: ai/event_vector_store.py - thêm/xóa vector, đếm số vector, đọc/ghi file vector
from ai.event_vector_store import (
    set_event_vector,
    remove_event_vector,
    count_vectors,
    load_store,
    save_store,
)

# từ file: dto/recommendation_dto.py - tình trạng kho vector (GET /vector-status)
from dto.recommendation_dto import VectorStatusResponse

# ====== Hằng số chỉ dùng trong file này ======
# Cứ bấy nhiêu giây đọc "hộp thư" event_ai_sync_logs 1 lần
# (admin/nhà tổ chức thêm hoặc sửa sự kiện thì có thư mới)
EVENT_SYNC_SECONDS = 5
# mỗi lần đọc tối đa bấy nhiêu thư chưa đọc (sự kiện cần tạo lại vector)
EVENT_SYNC_MAX_PER_ROUND = 200


def update_event_vectors(event_row_list: list[dict]) -> None:
    # Đổi nội dung nhiều sự kiện thành vector và lưu vào kho vector.
    # Mỗi sự kiện 2 đoạn chữ liền nhau: đoạn để tìm kiếm, rồi đoạn để so giống nhau
    text_list: list[str] = []
    event_row: dict
    for event_row in event_row_list:
        text_list.append(make_search_text(event_row))
        text_list.append(make_similar_text(event_row))
    vector_list: list[numpy.ndarray] = convert_events_to_vectors(text_list)
    row_position: int
    for row_position in range(len(event_row_list)):
        event_vector: numpy.ndarray = numpy.array(
            [vector_list[row_position * 2], vector_list[row_position * 2 + 1]]
        )
        set_event_vector(event_row_list[row_position]["id"], event_vector)


def create_all_event_vectors() -> None:
    # Tạo vector cho tất cả sự kiện (lần chạy đầu, hoặc vừa đổi model)
    start_time: float = time.time()
    event_row_list: list[dict] = get_all_event_texts()
    update_event_vectors(event_row_list)
    save_store()
    print(
        "Đã tạo vector Gemini cho",
        len(event_row_list),
        "sự kiện trong",
        round(time.time() - start_time, 1),
        "giây",
    )


def read_unread_event_changes() -> int:
    # Đọc hộp thư: tạo lại vector cho các sự kiện vừa thêm/sửa,
    # rồi đánh dấu thư đã đọc. Trả về số thư đã đọc

    # --- Bước 1: lấy các thư chưa đọc ---
    change_list: list[dict] = get_unread_event_changes(EVENT_SYNC_MAX_PER_ROUND)
    if len(change_list) == 0:
        return 0

    # --- Bước 2: tạo lại vector cho sự kiện trong từng thư
    # (sự kiện đã bị xóa khỏi DB thì xóa vector) ---
    changed_row_list: list[dict] = []
    change_row: dict
    for change_row in change_list:
        event_row: dict | None = get_event_text(change_row["event_id"])
        if event_row is None:
            remove_event_vector(change_row["event_id"])
        else:
            changed_row_list.append(event_row)
    update_event_vectors(changed_row_list)

    # --- Bước 3: lưu file vector rồi mới đánh dấu đã đọc
    # (tắt giữa chừng thì thư vẫn chưa đọc, lần sau làm lại) ---
    save_store()
    for change_row in change_list:
        mark_event_change_read(change_row["event_id"], change_row["updated_at"])
    print("Đã đọc", len(change_list), "thư, cập nhật vector của các sự kiện vừa thêm/sửa")
    return len(change_list)


def get_vector_status() -> VectorStatusResponse:
    # Số sự kiện đã có vector và số thư chưa đọc (sự kiện đang chờ tạo lại vector)
    return VectorStatusResponse(
        vector_count=count_vectors(),
        unread_change_count=count_unread_event_changes(),
    )


def event_vector_loop(stop_event: threading.Event) -> None:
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
