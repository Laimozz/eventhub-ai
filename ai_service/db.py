import psycopg2
from psycopg2.extras import RealDictCursor
from config import DB_CONFIG


def get_conn():
    """Tạo kết nối tới cơ sở dữ liệu PostgreSQL của EventHub"""
    return psycopg2.connect(**DB_CONFIG, cursor_factory=RealDictCursor)


def fetch_pending_sync_events():
    """
    Lấy danh sách các sự kiện đang có status = 'PENDING' trong hộp thư event_ai_sync_logs.
    Tự động nối bảng categories, venues, users (organizer) và gom danh sách khách mời (event_guests).
    """
    sql = """
    SELECT 
        e.id AS event_id,
        e.name AS title,
        e.description,
        e.status,
        e.start_time,
        e.end_time,
        c.name AS category_name,
        v.city,
        v.address,
        COALESCE(u.full_name, u.email) AS organizer_name,
        COALESCE(STRING_AGG(eg.name || ' (' || eg.role || ')', ', '), 'Không có') AS guests
    FROM event_ai_sync_logs log
    JOIN events e ON log.event_id = e.id
    JOIN categories c ON e.categories_id = c.id
    JOIN venues v ON e.venues_id = v.id
    JOIN users u ON e.organizer_id = u.id
    LEFT JOIN event_guests eg ON e.id = eg.events_id
    WHERE log.status = 'PENDING'
    GROUP BY e.id, c.name, v.city, v.address, u.full_name, u.email;
    """
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(sql)
            return cur.fetchall()


def fetch_all_events_for_rebuild():
    """Lấy toàn bộ sự kiện hợp lệ trong DB để tạo lại toàn bộ Vector từ đầu"""
    sql = """
    SELECT 
        e.id AS event_id,
        e.name AS title,
        e.description,
        e.status,
        e.start_time,
        e.end_time,
        c.name AS category_name,
        v.city,
        v.address,
        COALESCE(u.full_name, u.email) AS organizer_name,
        COALESCE(STRING_AGG(eg.name || ' (' || eg.role || ')', ', '), 'Không có') AS guests
    FROM events e
    JOIN categories c ON e.categories_id = c.id
    JOIN venues v ON e.venues_id = v.id
    JOIN users u ON e.organizer_id = u.id
    LEFT JOIN event_guests eg ON e.id = eg.events_id
    WHERE e.status IN ('APPROVED', 'ONGOING', 'COMPLETED')
    GROUP BY e.id, c.name, v.city, v.address, u.full_name, u.email;
    """
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(sql)
            return cur.fetchall()


def mark_sync_logs_processed(event_ids):
    """Đánh dấu các sự kiện trong hộp thư đã được Embedding xong"""
    if not event_ids:
        return
    sql = """
    UPDATE event_ai_sync_logs
    SET status = 'PROCESSED', processed_at = CURRENT_TIMESTAMP
    WHERE event_id = ANY(%s);
    """
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(sql, (event_ids,))
        conn.commit()


def fetch_pending_sync_users():
    """
    Lấy danh sách user cần đồng bộ profile từ hộp thư user_ai_sync_logs (status = 'PENDING').
    """
    sql = """
    SELECT 
        u.id AS user_id,
        u.full_name,
        u.email,
        COALESCE(u.gender, 'Chưa rõ') AS gender,
        u.date_of_birth,
        COALESCE(u.city, 'Toàn quốc') AS city,
        COALESCE(u.preferred_categories, 'Tất cả thể loại') AS preferred_categories,
        log.action_type
    FROM user_ai_sync_logs log
    JOIN users u ON log.users_id = u.id
    WHERE log.status = 'PENDING';
    """
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(sql)
            return cur.fetchall()


def mark_user_sync_logs_processed(user_ids):
    """Đánh dấu các user trong hộp thư đã được khởi tạo/cập nhật Vector Mỏ Neo"""
    if not user_ids:
        return
    sql = """
    UPDATE user_ai_sync_logs
    SET status = 'PROCESSED', processed_at = CURRENT_TIMESTAMP
    WHERE users_id = ANY(%s);
    """
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(sql, (user_ids,))
        conn.commit()


def fetch_user_profile(user_id):
    """Lấy thông tin hồ sơ của khách hàng để tạo Vector Mỏ Neo (Profile Anchor)"""
    if not user_id or user_id <= 0:
        return None
    sql = """
    SELECT 
        id AS user_id,
        full_name,
        email,
        gender,
        date_of_birth,
        city,
        preferred_categories
    FROM users
    WHERE id = %s;
    """
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(sql, (user_id,))
            return cur.fetchone()


def fetch_sync_queue_status():
    """Xem trạng thái hộp thư đồng bộ AI trên trang Admin"""
    sql = """
    SELECT 
        log.event_id,
        e.name AS event_title,
        log.action_type,
        log.status,
        log.edit_count,
        log.updated_at,
        log.processed_at
    FROM event_ai_sync_logs log
    JOIN events e ON log.event_id = e.id
    ORDER BY log.updated_at DESC
    LIMIT 50;
    """
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(sql)
            return cur.fetchall()


def fetch_user_timeline(user_id):
    """
    Lấy toàn bộ lịch sử hành vi của 1 khách hàng theo thứ tự thời gian (từ cũ đến mới):
    Kết hợp bảng user_event_interactions (VIEW, LIKE, SHARE...) và bảng bookings (PAID -> BOOK).
    """
    sql = """
    SELECT 
        ui.events_id AS event_id,
        UPPER(COALESCE(ui.interaction_type, 'VIEW')) AS action_type,
        COALESCE(ui.dwell_seconds, 0) AS dwell_seconds,
        ui.created_at AS action_time,
        e.end_time AS event_end_time
    FROM user_event_interactions ui
    JOIN events e ON ui.events_id = e.id
    WHERE ui.users_id = %s

    UNION ALL

    SELECT 
        b.events_id AS event_id,
        'BOOK' AS action_type,
        0 AS dwell_seconds,
        b.created_at AS action_time,
        e.end_time AS event_end_time
    FROM bookings b
    JOIN events e ON b.events_id = e.id
    WHERE b.users_id = %s AND b.status = 'PAID'

    ORDER BY action_time ASC;
    """
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(sql, (user_id, user_id))
            return cur.fetchall()


def fetch_available_candidate_ids():
    """
    Lấy danh sách các event_id ĐANG MỞ BÁN và CHƯA KẾT THÚC để làm ứng viên gợi ý.
    Đảm bảo không bao giờ gợi ý sự kiện đã kết thúc hoặc bị hủy cho khách.
    """
    sql = """
    SELECT id FROM events
    WHERE status IN ('APPROVED', 'ONGOING') AND end_time > CURRENT_TIMESTAMP
    ORDER BY start_time ASC;
    """
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(sql)
            return [str(row["id"]) for row in cur.fetchall()]


def fetch_available_candidate_events():
    """
    Lấy danh sách các sự kiện ĐANG MỞ BÁN và CHƯA KẾT THÚC kèm thông tin City để tính City Boost.
    """
    sql = """
    SELECT 
        e.id AS event_id,
        e.name AS title,
        c.name AS category,
        v.city
    FROM events e
    JOIN categories c ON e.categories_id = c.id
    JOIN venues v ON e.venues_id = v.id
    WHERE e.status IN ('APPROVED', 'ONGOING') AND e.end_time > CURRENT_TIMESTAMP
    ORDER BY e.start_time ASC;
    """
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(sql)
            return cur.fetchall()


def fetch_popular_active_events(top_k=6, user_city=None):
    """
    Fallback an toàn khi AI chưa kịp tính hoặc khách vãng lai:
    Lấy Top K sự kiện phổ biến nhất (nếu có user_city thì ưu tiên sự kiện cùng thành phố lên trước).
    """
    sql = """
    SELECT 
        e.id AS event_id,
        e.name AS title,
        c.name AS category,
        v.city,
        (COUNT(DISTINCT b.id) * 3 + COUNT(DISTINCT ui.id)) +
        (CASE WHEN %s IS NOT NULL AND LOWER(TRIM(v.city)) = LOWER(TRIM(%s)) THEN 50 ELSE 0 END) AS pop_score
    FROM events e
    JOIN categories c ON e.categories_id = c.id
    JOIN venues v ON e.venues_id = v.id
    LEFT JOIN bookings b ON e.id = b.events_id AND b.status = 'PAID'
    LEFT JOIN user_event_interactions ui ON e.id = ui.events_id
    WHERE e.status IN ('APPROVED', 'ONGOING') AND e.end_time > CURRENT_TIMESTAMP
    GROUP BY e.id, c.name, v.city
    ORDER BY pop_score DESC, e.start_time ASC
    LIMIT %s;
    """
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(sql, (user_city, user_city, top_k))
            return cur.fetchall()


def insert_interaction_log(user_id, event_id, action_type, dwell_seconds=0):
    """Ghi thêm 1 hành vi của khách hàng vào bảng user_event_interactions"""
    if not user_id or user_id <= 0:
        return None
    sql = """
    INSERT INTO user_event_interactions (users_id, events_id, interaction_type, dwell_seconds, created_at)
    VALUES (%s, %s, %s, %s, CURRENT_TIMESTAMP)
    RETURNING id;
    """
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(sql, (user_id, event_id, action_type.upper(), dwell_seconds))
            row = cur.fetchone()
            new_id = row["id"] if row else None
        conn.commit()
    return new_id


def save_recommendation_impression(user_id, recommended_ids):
    """
    Lưu lại bằng chứng AI đã hiển thị đúng 6 card nào cho user tại thời điểm gọi API.
    Trả về rec_log_id để Frontend gắn vào 6 card đó.
    """
    if not recommended_ids:
        return None
    actual_user_id = user_id if (user_id and user_id > 0) else None
    sql = """
    INSERT INTO ai_recommendation_logs (users_id, recommended_ids, created_at)
    VALUES (%s, %s, CURRENT_TIMESTAMP)
    RETURNING id;
    """
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(sql, (actual_user_id, recommended_ids))
            row = cur.fetchone()
            rec_log_id = row["id"] if row else None
        conn.commit()
    return rec_log_id


def update_impression_feedback(rec_log_id, clicked_event_id, is_booked=False):
    """
    Chấm điểm thực tế khi khách bấm vào 1 trong 6 card được gợi ý:
    Tự động tìm vị trí (1..6) của clicked_event_id trong mảng recommended_ids.
    """
    sql = """
    UPDATE ai_recommendation_logs
    SET 
        clicked_event_id = %s,
        hit_rank = array_position(recommended_ids, %s),
        is_booked = CASE WHEN %s = TRUE THEN TRUE ELSE is_booked END,
        clicked_at = CURRENT_TIMESTAMP
    WHERE id = %s AND %s = ANY(recommended_ids)
    RETURNING id, hit_rank, is_booked;
    """
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(sql, (clicked_event_id, clicked_event_id, is_booked, rec_log_id, clicked_event_id))
            row = cur.fetchone()
        conn.commit()
    return row


def fetch_real_impression_metrics():
    """
    Tổng hợp bảng điểm thực tế từ các phiên hiển thị 6 card trên giao diện Web.
    """
    sql = """
    SELECT 
        COUNT(*) AS total_sessions,
        COUNT(clicked_event_id) AS hit_sessions,
        COUNT(*) FILTER (WHERE is_booked = TRUE) AS booked_sessions,
        COALESCE(AVG(CASE WHEN hit_rank IS NOT NULL THEN 1.0 / hit_rank ELSE 0.0 END), 0.0) AS mrr_score,
        COALESCE(AVG(CASE WHEN hit_rank IS NOT NULL THEN 1.0 / (LN(hit_rank + 1) / LN(2)) ELSE 0.0 END), 0.0) AS ndcg_score,
        COUNT(*) FILTER (WHERE hit_rank = 1) AS card_1_clicks,
        COUNT(*) FILTER (WHERE hit_rank = 2) AS card_2_clicks,
        COUNT(*) FILTER (WHERE hit_rank = 3) AS card_3_clicks,
        COUNT(*) FILTER (WHERE hit_rank = 4) AS card_4_clicks,
        COUNT(*) FILTER (WHERE hit_rank = 5) AS card_5_clicks,
        COUNT(*) FILTER (WHERE hit_rank = 6) AS card_6_clicks
    FROM ai_recommendation_logs;
    """
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(sql)
            return cur.fetchone()


def fetch_all_users_with_activity():
    """Lấy danh sách các user_id có tương tác để phục vụ đánh giá Offline Leave-One-Out"""
    sql = """
    SELECT DISTINCT users_id FROM user_event_interactions
    UNION
    SELECT DISTINCT users_id FROM bookings WHERE status = 'PAID';
    """
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(sql)
            return [row["users_id"] for row in cur.fetchall()]


def fetch_events_summary_by_ids(event_ids):
    """
    Lấy đầy đủ thông tin chuẩn (ảnh, giá min, ngày giờ, địa điểm, thể loại)
    từ PostgreSQL cho danh sách ID sự kiện được gợi ý, bảo toàn đúng thứ tự xếp hạng.
    """
    if not event_ids:
        return []

    int_ids = [int(eid) for eid in event_ids]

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
        COALESCE((SELECT MIN(t.price) FROM ticket_types t WHERE t.events_id = e.id), 0) AS "startingPrice",
        c.name AS "categoryName"
    FROM events e
    JOIN categories c ON e.categories_id = c.id
    JOIN venues v ON e.venues_id = v.id
    WHERE e.id = ANY(%s);
    """
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(sql, (int_ids,))
            rows = cur.fetchall()

    lookup = {row["id"]: row for row in rows}
    ordered_results = []
    for eid in int_ids:
        if eid in lookup:
            item = dict(lookup[eid])
            if item.get("startingPrice") is not None:
                item["startingPrice"] = float(item["startingPrice"])
            ordered_results.append(item)
    return ordered_results
