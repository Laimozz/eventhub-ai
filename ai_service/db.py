# Các câu truy vấn PostgreSQL. File này CHỈ ĐỌC dữ liệu sự kiện/vé, không ghi log user vào DB.

# thư viện: psycopg2 - kết nối PostgreSQL
import psycopg2
# thư viện: psycopg2 - RealDictCursor trả mỗi dòng dạng dict (truy cập bằng tên cột)
from psycopg2.extras import RealDictCursor
# từ file: config.py - thông tin kết nối DB và danh sách trạng thái sự kiện được gợi ý
from config import DB_CONFIG, ACTIVE_EVENT_STATUS_LIST

# DB lưu giờ UTC (không có múi giờ), nên "bây giờ" cũng phải lấy theo UTC
NOW_UTC = "(CURRENT_TIMESTAMP AT TIME ZONE 'UTC')"


def run_select(sql, params):
    # Chạy 1 câu SELECT và trả về list các dòng (mỗi dòng là dict)
    # hàm thư viện psycopg2: mở kết nối tới DB
    connection = psycopg2.connect(cursor_factory=RealDictCursor, **DB_CONFIG)
    try:
        with connection.cursor() as cursor:
            # hàm thư viện psycopg2: chạy câu lệnh SQL với tham số (tránh SQL injection)
            cursor.execute(sql, params)
            # hàm thư viện psycopg2: lấy hết kết quả
            row_list = cursor.fetchall()
    finally:
        # hàm thư viện psycopg2: đóng kết nối
        connection.close()
    return row_list


def fetch_active_event_list_by_ids(event_id_list):
    # Lấy thông tin hiển thị của các sự kiện CHƯA KẾT THÚC, giữ đúng thứ tự của event_id_list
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
    row_list = run_select(sql, params)

    # --- Bước 1: đưa kết quả vào dict để tra theo id ---
    event_by_id = {}
    for row in row_list:
        event_data = dict(row)
        # Giá kiểu Decimal không trả JSON được, đổi sang float
        event_data["startingPrice"] = float(event_data["startingPrice"])
        event_by_id[event_data["id"]] = event_data

    # --- Bước 2: xếp lại theo đúng thứ tự gợi ý (sự kiện đã kết thúc sẽ không có trong dict nên tự bị bỏ) ---
    ordered_event_list = []
    for event_id in event_id_list:
        if event_id in event_by_id:
            ordered_event_list.append(event_by_id[event_id])
    return ordered_event_list


def fetch_seed_event_list(event_id_list):
    # Lấy thể loại, nhà tổ chức, thành phố, tên của các sự kiện gốc (kể cả đã kết thúc) để tìm sự kiện liên quan
    if len(event_id_list) == 0:
        return []

    sql = """
    SELECT e.id, e.name, e.categories_id, e.organizer_id, v.city
    FROM events e
    JOIN venues v ON v.id = e.venues_id
    WHERE e.id = ANY(%(event_id_list)s)
    """
    return run_select(sql, {"event_id_list": event_id_list})


def fetch_related_candidate_list(seed_event, text_query, point_dict, limit):
    # Tìm các sự kiện CHƯA KẾT THÚC liên quan tới 1 sự kiện gốc:
    # cùng thể loại / cùng nhà tổ chức / tên-mô tả có chữ giống (full text search của PostgreSQL)
    # Trả về list dòng có id và related_point (điểm liên quan)
    sql = """
    SELECT
        e.id,
        (CASE WHEN e.categories_id = %(category_id)s THEN %(category_point)s ELSE 0 END)
        + (CASE WHEN e.organizer_id = %(organizer_id)s THEN %(organizer_point)s ELSE 0 END)
        + (CASE WHEN LOWER(v.city) = LOWER(%(city)s) THEN %(city_point)s ELSE 0 END)
        + %(text_point)s * ts_rank(
            to_tsvector('simple', e.name || ' ' || COALESCE(e.description, '')),
            websearch_to_tsquery('simple', %(text_query)s)
        ) AS related_point
    FROM events e
    JOIN venues v ON v.id = e.venues_id
    WHERE e.status = ANY(%(status_list)s)
      AND e.end_time > """ + NOW_UTC + """
      AND e.id <> %(seed_id)s
      AND (
            e.categories_id = %(category_id)s
         OR e.organizer_id = %(organizer_id)s
         OR to_tsvector('simple', e.name || ' ' || COALESCE(e.description, ''))
            @@ websearch_to_tsquery('simple', %(text_query)s)
      )
    ORDER BY related_point DESC
    LIMIT %(limit)s
    """
    params = {
        "seed_id": seed_event["id"],
        "category_id": seed_event["categories_id"],
        "organizer_id": seed_event["organizer_id"],
        "city": seed_event["city"],
        "text_query": text_query,
        "category_point": point_dict["category"],
        "organizer_point": point_dict["organizer"],
        "city_point": point_dict["city"],
        "text_point": point_dict["text"],
        "status_list": ACTIVE_EVENT_STATUS_LIST,
        "limit": limit,
    }
    return run_select(sql, params)


def fetch_hot_event_list(exclude_event_id_list, min_days, limit):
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
          AND e.id <> ALL(%(exclude_event_id_list)s::int[])
        GROUP BY e.id
    ) AS event_sale
    WHERE sold_ticket_count > 0
    ORDER BY hot_score DESC, id DESC
    LIMIT %(limit)s
    """
    params = {
        "exclude_event_id_list": exclude_event_id_list,
        "min_days": min_days,
        "status_list": ACTIVE_EVENT_STATUS_LIST,
        "limit": limit,
    }
    return run_select(sql, params)
