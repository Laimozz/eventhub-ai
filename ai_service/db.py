# Các câu truy vấn PostgreSQL. Đọc sự kiện và vé; chỉ GHI 1 việc nhẹ: đánh dấu đã tạo vector trong event_ai_sync_logs.
# Log user KHÔNG bao giờ ghi vào DB (đi qua hàng đợi RAM và file, xem log_queue.py, worker.py).

# thư viện: psycopg2 - kết nối PostgreSQL
import psycopg2
# thư viện: psycopg2 - RealDictCursor trả mỗi dòng dạng dict (lấy giá trị bằng tên cột)
from psycopg2.extras import RealDictCursor
# từ file: config.py - thông tin kết nối DB và danh sách trạng thái sự kiện được gợi ý
from config import DB_CONFIG, ACTIVE_EVENT_STATUS_LIST

# DB lưu giờ UTC, nên "bây giờ" cũng phải lấy theo giờ UTC
NOW_UTC = "(CURRENT_TIMESTAMP AT TIME ZONE 'UTC')"


def run_query(sql, params):
    # Chạy 1 câu SELECT và trả về list các dòng (mỗi dòng là dict)
    # hàm thư viện psycopg2: mở kết nối tới DB
    connection = psycopg2.connect(cursor_factory=RealDictCursor, **DB_CONFIG)
    try:
        with connection.cursor() as cursor:
            # hàm thư viện psycopg2: chạy câu SQL, truyền tham số riêng (tránh lỗi bảo mật SQL injection)
            cursor.execute(sql, params)
            # hàm thư viện psycopg2: lấy hết kết quả
            row_list = cursor.fetchall()
    finally:
        # hàm thư viện psycopg2: đóng kết nối
        connection.close()
    return row_list


def run_update(sql, params):
    # Chạy 1 câu UPDATE / INSERT / DELETE rồi lưu lại
    # hàm thư viện psycopg2: mở kết nối tới DB
    connection = psycopg2.connect(**DB_CONFIG)
    try:
        with connection.cursor() as cursor:
            # hàm thư viện psycopg2: chạy câu SQL, truyền tham số riêng
            cursor.execute(sql, params)
        # hàm thư viện psycopg2: lưu thay đổi
        connection.commit()
    finally:
        # hàm thư viện psycopg2: đóng kết nối
        connection.close()


def get_not_ended_events_by_ids(event_id_list):
    # Lấy thông tin để hiển thị của các sự kiện CHƯA KẾT THÚC, giữ đúng thứ tự trong event_id_list
    if len(event_id_list) == 0:
        return []

    sql = """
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
        COALESCE((SELECT MIN(t.price) FROM ticket_types t WHERE t.events_id = e.id), 0) AS "startingPrice"
    FROM events e
    JOIN venues v ON v.id = e.venues_id
    JOIN categories c ON c.id = e.categories_id
    WHERE e.id = ANY(%(event_id_list)s)
      AND e.status = ANY(%(status_list)s)
      AND e.end_time > """ + NOW_UTC + """
    """
    params = {"event_id_list": event_id_list, "status_list": ACTIVE_EVENT_STATUS_LIST}
    row_list = run_query(sql, params)

    # --- Bước 1: đưa kết quả vào dict để tìm theo id ---
    event_by_id = {}
    for row in row_list:
        event_data = dict(row)
        # Giá kiểu Decimal không trả JSON được, đổi sang float
        event_data["startingPrice"] = float(event_data["startingPrice"])
        event_by_id[event_data["id"]] = event_data

    # --- Bước 2: xếp lại theo đúng thứ tự ban đầu (sự kiện đã kết thúc không có trong dict nên tự bị bỏ) ---
    ordered_event_list = []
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
        STRING_AGG(eg.name || COALESCE(' (' || eg.role || ')', ''), ', ') AS guests
    FROM events e
    JOIN categories c ON c.id = e.categories_id
    JOIN venues v ON v.id = e.venues_id
    JOIN users u ON u.id = e.organizer_id
    LEFT JOIN event_guests eg ON eg.events_id = e.id
"""


def get_all_event_texts():
    # Lấy nội dung của TẤT CẢ sự kiện để đổi thành vector (dùng khi tạo lại toàn bộ vector)
    sql = EVENT_TEXT_SQL + " GROUP BY e.id, c.name, v.city, v.address, u.full_name, u.email ORDER BY e.id"
    return run_query(sql, {})


def get_event_text(event_id):
    # Lấy nội dung của 1 sự kiện để đổi thành vector. Sự kiện không còn trong DB (đã bị xóa) thì trả về None
    sql = (EVENT_TEXT_SQL + " WHERE e.id = %(event_id)s"
           + " GROUP BY e.id, c.name, v.city, v.address, u.full_name, u.email")
    row_list = run_query(sql, {"event_id": event_id})
    if len(row_list) == 0:
        return None
    return row_list[0]


# ---- "Hộp thư" event_ai_sync_logs: mỗi khi admin/nhà tổ chức thêm hoặc sửa sự kiện, trigger của backend
# ---- bỏ 1 thư PENDING (chưa đọc). Sửa nhiều lần liên tiếp thì trigger gộp lại thành 1 thư.

def get_unread_event_changes(limit):
    # Lấy các thư chưa đọc (status = PENDING), thư cũ trước
    sql = """
    SELECT event_id, updated_at
    FROM event_ai_sync_logs
    WHERE status = 'PENDING'
    ORDER BY updated_at
    LIMIT %(limit)s
    """
    return run_query(sql, {"limit": limit})


def mark_event_change_read(event_id, updated_at):
    # Đánh dấu 1 thư là đã đọc (status = PROCESSED). Chỉ đánh dấu nếu updated_at chưa đổi: nếu sự kiện bị sửa thêm
    # lần nữa trong lúc đang tạo vector thì thư vẫn là chưa đọc, lần sau tạo lại (không bỏ sót lần sửa nào)
    sql = """
    UPDATE event_ai_sync_logs
    SET status = 'PROCESSED', processed_at = CURRENT_TIMESTAMP
    WHERE event_id = %(event_id)s AND updated_at = %(updated_at)s
    """
    run_update(sql, {"event_id": event_id, "updated_at": updated_at})


def count_unread_event_changes():
    # Đếm số thư chưa đọc (số sự kiện đang chờ tạo lại vector)
    row_list = run_query("SELECT COUNT(*) AS unread_count FROM event_ai_sync_logs WHERE status = 'PENDING'", {})
    return row_list[0]["unread_count"]


def search_events_by_keyword(query_text, limit, only_not_ended):
    # Tìm sự kiện có chữ khớp với câu tìm kiếm (full-text search của PostgreSQL), điểm khớp cao đứng trước.
    # Giống BM25 của Elasticsearch: sự kiện chỉ cần khớp ÍT NHẤT 1 từ, khớp càng nhiều từ thì điểm càng cao
    # (nếu bắt khớp đủ mọi từ thì câu hỏi tự nhiên như "cuối tuần muốn nghe nhạc nhẹ" gần như không ra kết quả)
    word_list = []
    for raw_word in query_text.lower().split():
        clean_word = ""
        for character in raw_word:
            if character.isalnum():
                clean_word = clean_word + character
        if clean_word != "" and clean_word not in word_list:
            word_list.append(clean_word)
    if len(word_list) == 0:
        return []
    # websearch_to_tsquery hiểu chữ "or" giữa các từ: "đêm or nhạc or rock"
    query_text = " or ".join(word_list)

    sql = """
    SELECT e.id,
           ts_rank(
               to_tsvector('simple', e.name || ' ' || COALESCE(e.description, '') || ' ' || c.name || ' ' || v.city),
               websearch_to_tsquery('simple', %(query_text)s)
           ) AS keyword_score
    FROM events e
    JOIN categories c ON c.id = e.categories_id
    JOIN venues v ON v.id = e.venues_id
    WHERE to_tsvector('simple', e.name || ' ' || COALESCE(e.description, '') || ' ' || c.name || ' ' || v.city)
          @@ websearch_to_tsquery('simple', %(query_text)s)
    """
    if only_not_ended == True:
        sql = sql + " AND e.status = ANY(%(status_list)s) AND e.end_time > " + NOW_UTC
    sql = sql + " ORDER BY keyword_score DESC, e.id LIMIT %(limit)s"
    params = {"query_text": query_text, "status_list": ACTIVE_EVENT_STATUS_LIST, "limit": limit}
    return run_query(sql, params)


def get_not_ended_event_ids(event_id_list):
    # Trong danh sách event_id, lấy ra các sự kiện CHƯA KẾT THÚC
    if len(event_id_list) == 0:
        return []
    sql = ("SELECT id FROM events WHERE id = ANY(%(event_id_list)s) AND status = ANY(%(status_list)s) AND end_time > "
           + NOW_UTC)
    row_list = run_query(sql, {"event_id_list": event_id_list, "status_list": ACTIVE_EVENT_STATUS_LIST})
    id_list = []
    for row in row_list:
        id_list.append(row["id"])
    return id_list


def find_hot_events_in_db(skip_event_id_list, min_days, limit):
    # Sự kiện hot = số vé đã bán / số ngày đã mở bán, lấy top. Chỉ lấy sự kiện CHƯA KẾT THÚC.
    # Vé đã bán = quantity - remaining_quantity - reserved_quantity (giống cách tính của backend)
    sql = """
    SELECT id, sold_ticket_count, selling_days, sold_ticket_count / selling_days AS hot_score
    FROM (
        SELECT
            e.id,
            SUM(tt.quantity - tt.remaining_quantity - tt.reserved_quantity) AS sold_ticket_count,
            GREATEST(
                EXTRACT(EPOCH FROM (""" + NOW_UTC + """ - MIN(tt.sale_start_time))) / 86400.0,
                %(min_days)s
            ) AS selling_days
        FROM events e
        JOIN ticket_types tt ON tt.events_id = e.id
        WHERE e.status = ANY(%(status_list)s)
          AND e.end_time > """ + NOW_UTC + """
          AND e.id <> ALL(%(skip_event_id_list)s::int[])
        GROUP BY e.id
    ) AS event_sale
    WHERE sold_ticket_count > 0
    ORDER BY hot_score DESC, id DESC
    LIMIT %(limit)s
    """
    params = {
        "skip_event_id_list": skip_event_id_list,
        "min_days": min_days,
        "status_list": ACTIVE_EVENT_STATUS_LIST,
        "limit": limit,
    }
    return run_query(sql, params)
