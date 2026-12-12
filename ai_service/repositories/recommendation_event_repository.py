# RecommendationEventRepository: tầng SQL của gợi ý / tìm kiếm / vector sự kiện.
# Đọc sự kiện và vé; chỉ GHI 1 việc nhẹ:
# đánh dấu đã tạo vector trong event_ai_sync_logs.
# Log user KHÔNG bao giờ ghi vào DB (đi qua hàng đợi RAM và file,
# xem workers/interaction_log_queue.py, workers/interaction_score_worker.py).

# từ file: repositories/base_db.py - hàm chạy SQL dùng chung, giờ UTC
from repositories.base_db import run_query, run_update, NOW_UTC

# từ file: dto/recommendation_dto.py - 1 sự kiện để hiển thị trên card
from dto.recommendation_dto import EventItem

# ====== Hằng số chỉ dùng trong file này ======
# Chỉ gợi ý sự kiện có trạng thái này (và giờ kết thúc phải sau bây giờ)
ACTIVE_EVENT_STATUS_LIST = ["APPROVED", "ONGOING"]

# Ghi chú: các câu SQL dưới đây dùng f-string chỉ để chèn hằng số NOW_UTC (giờ UTC hiện tại).
# Giá trị do người dùng gửi lên luôn truyền qua tham số %(...)s, không bao giờ ghép vào chuỗi.


def get_not_ended_events_by_ids(event_id_list: list[int]) -> list[EventItem]:
    # Lấy thông tin để hiển thị của các sự kiện CHƯA KẾT THÚC,
    # giữ đúng thứ tự trong event_id_list. Trả về list EventItem
    if len(event_id_list) == 0:
        return []

    sql_text: str = f"""
    SELECT
        e.id,
        e.name,
        e.description,
        e.thumbnail_image_url AS "thumbnailImageUrl",
        e.banner_image_url AS "bannerImageUrl",
        TO_CHAR(e.start_time, 'YYYY-MM-DD"T"HH24:MI:SS') AS "startTime",
        TO_CHAR(e.end_time, 'YYYY-MM-DD"T"HH24:MI:SS') AS "endTime",
        v.city,
        v.address,
        c.name AS "categoryName",
        COALESCE(
            (SELECT MIN(t.price) FROM ticket_types t WHERE t.events_id = e.id), 0
        ) AS "startingPrice",
        e.status,
        -- Trạng thái bán vé, tính giống backend (EventService.salesStatus) để frontend hiện
        -- đúng nhãn "Đang bán / Hết vé / Sắp mở bán" như kết quả tìm kiếm của backend
        CASE
            WHEN {NOW_UTC} >= e.start_time THEN 'SALES_ENDED'
            WHEN e.status <> 'APPROVED' THEN 'UNAVAILABLE'
            WHEN EXISTS (SELECT 1 FROM ticket_types t WHERE t.events_id = e.id AND t.status = 'ACTIVE'
                         AND {NOW_UTC} >= t.sale_start_time AND {NOW_UTC} < t.sale_end_time
                         AND t.remaining_quantity > 0) THEN 'ON_SALE'
            WHEN EXISTS (SELECT 1 FROM ticket_types t WHERE t.events_id = e.id AND t.status = 'ACTIVE'
                         AND {NOW_UTC} >= t.sale_start_time AND {NOW_UTC} < t.sale_end_time)
                 THEN 'SOLD_OUT'
            WHEN EXISTS (SELECT 1 FROM ticket_types t WHERE t.events_id = e.id AND t.status = 'ACTIVE'
                         AND {NOW_UTC} < t.sale_start_time) THEN 'NOT_ON_SALE'
            WHEN EXISTS (SELECT 1 FROM ticket_types t WHERE t.events_id = e.id AND t.status = 'ACTIVE')
                 THEN 'SALES_ENDED'
            ELSE 'UNAVAILABLE'
        END AS "salesStatus"
    FROM events e
    JOIN venues v ON v.id = e.venues_id
    JOIN categories c ON c.id = e.categories_id
    WHERE e.id = ANY(%(event_id_list)s)
      AND e.status = ANY(%(status_list)s)
      AND e.end_time > {NOW_UTC}
    """
    sql_params: dict[str, object] = {
        "event_id_list": event_id_list,
        "status_list": ACTIVE_EVENT_STATUS_LIST,
    }

    # --- Bước 1: mỗi dòng đóng gói thành 1 EventItem, đưa vào dict để tìm theo id ---
    event_by_id: dict[int, EventItem] = {}
    row_data: dict
    for row_data in run_query(sql_text, sql_params):
        event_item: EventItem = EventItem(
            id=row_data["id"],
            name=row_data["name"],
            description=row_data["description"],
            thumbnailImageUrl=row_data["thumbnailImageUrl"],
            bannerImageUrl=row_data["bannerImageUrl"],
            startTime=row_data["startTime"],
            endTime=row_data["endTime"],
            city=row_data["city"],
            address=row_data["address"],
            categoryName=row_data["categoryName"],
            # Giá kiểu Decimal không trả JSON được, đổi sang float
            startingPrice=float(row_data["startingPrice"]),
            status=row_data["status"],
            salesStatus=row_data["salesStatus"],
        )
        event_by_id[event_item.id] = event_item

    # --- Bước 2: xếp lại theo đúng thứ tự ban đầu
    # (sự kiện đã kết thúc không có trong dict nên tự bị bỏ) ---
    ordered_event_list: list[EventItem] = []
    event_id: int
    for event_id in event_id_list:
        if event_id in event_by_id:
            ordered_event_list.append(event_by_id[event_id])
    return ordered_event_list


EVENT_TEXT_SQL = """
    SELECT
        e.id,
        e.name,
        e.description,
        c.name AS category_name,
        v.city,
        v.address,
        COALESCE(u.full_name, u.email) AS organizer_name,
        STRING_AGG(eg.name || COALESCE(' (' || eg.role || ')', ''), ', ' ORDER BY eg.id) AS guests
    FROM events e
    JOIN categories c ON c.id = e.categories_id
    JOIN venues v ON v.id = e.venues_id
    JOIN users u ON u.id = e.organizer_id
    LEFT JOIN event_guests eg ON eg.events_id = e.id
"""


def get_all_event_texts() -> list[dict]:
    # Lấy nội dung của tất cả sự kiện để đổi thành vector (tạo lại toàn bộ kho vector)
    sql_text: str = (
        EVENT_TEXT_SQL
        + " GROUP BY e.id, c.name, v.city, v.address, u.full_name, u.email ORDER BY e.id"
    )
    return run_query(sql_text, {})


def get_event_text(event_id: int) -> dict | None:
    # Lấy nội dung của 1 sự kiện để đổi thành vector.
    # Sự kiện không còn trong DB (đã bị xóa) thì trả về None
    sql_text: str = (
        EVENT_TEXT_SQL
        + " WHERE e.id = %(event_id)s"
        + " GROUP BY e.id, c.name, v.city, v.address, u.full_name, u.email"
    )
    row_list: list[dict] = run_query(sql_text, {"event_id": event_id})
    if len(row_list) == 0:
        return None
    return row_list[0]


# ---- "Hộp thư" event_ai_sync_logs ----
# Mỗi khi tạo / sửa / duyệt / từ chối / hủy sự kiện, backend (AiOutboxService.logEventOutbox)
# bỏ 1 thư PENDING (chưa đọc), ghi chung transaction với việc lưu sự kiện.
# Sửa nhiều lần liên tiếp thì gộp lại thành 1 thư (mỗi sự kiện 1 dòng, tăng edit_count).


def get_unread_event_changes(row_limit: int) -> list[dict]:
    # Lấy các thư chưa đọc (status = PENDING), thư cũ trước
    sql_text: str = """
    SELECT event_id, updated_at
    FROM event_ai_sync_logs
    WHERE status = 'PENDING'
    ORDER BY updated_at
    LIMIT %(limit)s
    """
    return run_query(sql_text, {"limit": row_limit})


def mark_event_change_read(event_id: int, updated_time: object) -> None:
    # Đánh dấu 1 thư là đã đọc (status = PROCESSED).
    # Chỉ đánh dấu nếu updated_time chưa đổi: nếu sự kiện bị sửa thêm
    # lần nữa trong lúc đang tạo vector thì thư vẫn là chưa đọc,
    # lần sau tạo lại (không bỏ sót lần sửa nào)
    sql_text: str = f"""
    UPDATE event_ai_sync_logs
    SET status = 'PROCESSED', processed_at = {NOW_UTC}
    WHERE event_id = %(event_id)s AND updated_at = %(updated_at)s
    """
    run_update(
        sql_text,
        {
            "event_id": event_id,
            "updated_at": updated_time,
        },
    )


def count_unread_event_changes() -> int:
    # Đếm số thư chưa đọc (số sự kiện đang chờ tạo lại vector)
    sql_text: str = (
        "SELECT COUNT(*) AS unread_count FROM event_ai_sync_logs WHERE status = 'PENDING'"
    )
    row_list: list[dict] = run_query(sql_text, {})
    return row_list[0]["unread_count"]


def find_hot_events(
    skip_event_id_list: list[int], min_days: float, row_limit: int
) -> dict[int, float]:
    # Sự kiện CHƯA KẾT THÚC để lấp chỗ trống trong mục "Gợi ý cho bạn" (khách chưa đăng nhập,
    # user chưa có sự kiện yêu thích, hoặc đã hết sự kiện giống):
    #   - sự kiện hot trước: điểm hot = số vé đã bán / số ngày đã mở bán (ít nhất min_days ngày)
    #   - sự kiện chưa bán được vé xếp sau, sắp diễn ra trước
    # Vé đã bán = quantity - remaining_quantity - reserved_quantity (giống cách tính của backend)
    # Trả về: dict {id sự kiện: điểm hot}, hot nhất đứng trước (chưa bán vé nào thì điểm 0)
    sql_text: str = f"""
    SELECT e.id, COALESCE(sale.sold_ticket_count / sale.selling_days, 0) AS hot_score
    FROM events e
    LEFT JOIN (
        SELECT
            tt.events_id,
            SUM(tt.quantity - tt.remaining_quantity - tt.reserved_quantity) AS sold_ticket_count,
            GREATEST(
                EXTRACT(EPOCH FROM ({NOW_UTC} - MIN(tt.sale_start_time))) / 86400.0,
                %(min_days)s
            ) AS selling_days
        FROM ticket_types tt
        GROUP BY tt.events_id
    ) AS sale ON sale.events_id = e.id
    WHERE e.status = ANY(%(status_list)s)
      AND e.end_time > {NOW_UTC}
      AND e.id <> ALL(%(skip_event_id_list)s::int[])
    ORDER BY hot_score DESC, e.start_time, e.id
    LIMIT %(limit)s
    """
    sql_params: dict[str, object] = {
        "skip_event_id_list": skip_event_id_list,
        "min_days": min_days,
        "status_list": ACTIVE_EVENT_STATUS_LIST,
        "limit": row_limit,
    }
    hot_score_by_event_id: dict[int, float] = {}
    row_data: dict
    for row_data in run_query(sql_text, sql_params):
        hot_score_by_event_id[row_data["id"]] = float(row_data["hot_score"])
    return hot_score_by_event_id
