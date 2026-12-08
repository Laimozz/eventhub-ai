# Tầng SQL của gợi ý / tìm kiếm / vector sự kiện. Đọc sự kiện và vé; chỉ GHI 1 việc nhẹ:
# đánh dấu đã tạo vector trong event_ai_sync_logs.
# Log user KHÔNG bao giờ ghi vào DB (đi qua hàng đợi RAM và file,
# xem workers/log_queue.py, workers/worker.py).

# thư viện chuẩn Python: unicodedata - đưa chữ về dạng dựng sẵn (NFC) trước khi bỏ dấu
import unicodedata


# từ file: repositories/base_db.py - hàm chạy SQL dùng chung, giờ UTC
from repositories.base_db import run_query, run_update, NOW_UTC

# từ file: schemas/recommend_schema.py - 1 sự kiện để hiển thị trên card
from schemas.recommend_schema import EventItem

# ====== Hằng số chỉ dùng trong file này ======
# Chỉ gợi ý sự kiện có trạng thái này (và giờ kết thúc phải sau bây giờ)
ACTIVE_EVENT_STATUS_LIST = ["APPROVED", "ONGOING"]

# Ghi chú: các câu SQL dưới đây dùng f-string chỉ để chèn hằng số NOW_UTC (giờ UTC hiện tại)
# và 2 chuỗi chữ cái cố định của hàm translate (bỏ dấu tiếng Việt).
# Giá trị do người dùng gửi lên luôn truyền qua tham số %(...)s, không bao giờ ghép vào chuỗi.

# Bỏ dấu tiếng Việt để "am nhac" khớp "âm nhạc": chữ có dấu ở VIETNAMESE_ACCENTED đổi thành chữ
# cùng vị trí ở VIETNAMESE_PLAIN. Dùng hàm translate có sẵn của PostgreSQL nên không cần cài
# extension unaccent; câu tìm kiếm cũng bỏ dấu bằng đúng bảng này (hàm remove_accents).
VIETNAMESE_ACCENTED = (
    "àáạảãâầấậẩẫăằắặẳẵèéẹẻẽêềếệểễìíịỉĩòóọỏõôồốộổỗơờớợởỡùúụủũưừứựửữỳýỵỷỹđ"
    "ÀÁẠẢÃÂẦẤẬẨẪĂẰẮẶẲẴÈÉẸẺẼÊỀẾỆỂỄÌÍỊỈĨÒÓỌỎÕÔỒỐỘỔỖƠỜỚỢỞỠÙÚỤỦŨƯỪỨỰỬỮỲÝỴỶỸĐ"
)
VIETNAMESE_PLAIN = (
    "aaaaaaaaaaaaaaaaaeeeeeeeeeeeiiiiiooooooooooooooooouuuuuuuuuuuyyyyyd"
    "AAAAAAAAAAAAAAAAAEEEEEEEEEEEIIIIIOOOOOOOOOOOOOOOOOUUUUUUUUUUUYYYYYD"
)
REMOVE_ACCENT_TABLE = str.maketrans(VIETNAMESE_ACCENTED, VIETNAMESE_PLAIN)
# Câu tìm kiếm chỉ lấy tối đa bấy nhiêu từ đầu tiên để tìm theo từ khóa
KEYWORD_MAX_WORDS = 10


def remove_accents(text):
    # Bỏ dấu tiếng Việt và viết thường: "Âm Nhạc" -> "am nhac".
    # NFC trước: bàn phím một số máy gõ "â" thành 2 ký tự ("a" + dấu mũ), bảng trên không nhận ra
    return unicodedata.normalize("NFC", text).translate(REMOVE_ACCENT_TABLE).lower()


def get_not_ended_events_by_ids(event_id_list):
    # Lấy thông tin để hiển thị của các sự kiện CHƯA KẾT THÚC,
    # giữ đúng thứ tự trong event_id_list. Trả về list EventItem
    if len(event_id_list) == 0:
        return []

    sql = f"""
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
    params = {"event_id_list": event_id_list, "status_list": ACTIVE_EVENT_STATUS_LIST}

    # --- Bước 1: mỗi dòng đóng gói thành 1 EventItem, đưa vào dict để tìm theo id ---
    event_by_id = {}
    for row in run_query(sql, params):
        event_data = dict(row)
        # Giá kiểu Decimal không trả JSON được, đổi sang float
        event_data["startingPrice"] = float(event_data["startingPrice"])
        event_by_id[event_data["id"]] = EventItem(**event_data)

    # --- Bước 2: xếp lại theo đúng thứ tự ban đầu
    # (sự kiện đã kết thúc không có trong dict nên tự bị bỏ) ---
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
        STRING_AGG(eg.name || COALESCE(' (' || eg.role || ')', ''), ', ' ORDER BY eg.id) AS guests
    FROM events e
    JOIN categories c ON c.id = e.categories_id
    JOIN venues v ON v.id = e.venues_id
    JOIN users u ON u.id = e.organizer_id
    LEFT JOIN event_guests eg ON eg.events_id = e.id
"""


def get_all_event_texts(only_not_ended=False):
    # Lấy nội dung của tất cả sự kiện để đổi thành vector
    #   only_not_ended = False: mọi sự kiện (tạo lại toàn bộ vector)
    #   only_not_ended = True : chỉ sự kiện chưa kết thúc (ô tìm kiếm xếp hạng bằng Gemini)
    not_ended_condition = ""
    if only_not_ended == True:
        not_ended_condition = f" WHERE e.status = ANY(%(status_list)s) AND e.end_time > {NOW_UTC}"
    sql = (
        EVENT_TEXT_SQL
        + not_ended_condition
        + " GROUP BY e.id, c.name, v.city, v.address, u.full_name, u.email ORDER BY e.id"
    )
    return run_query(sql, {"status_list": ACTIVE_EVENT_STATUS_LIST})


def get_event_text(event_id):
    # Lấy nội dung của 1 sự kiện để đổi thành vector.
    # Sự kiện không còn trong DB (đã bị xóa) thì trả về None
    sql = (
        EVENT_TEXT_SQL
        + " WHERE e.id = %(event_id)s"
        + " GROUP BY e.id, c.name, v.city, v.address, u.full_name, u.email"
    )
    row_list = run_query(sql, {"event_id": event_id})
    if len(row_list) == 0:
        return None
    return row_list[0]


# ---- "Hộp thư" event_ai_sync_logs ----
# Mỗi khi admin/nhà tổ chức thêm hoặc sửa sự kiện, trigger của backend bỏ 1 thư PENDING (chưa đọc).
# Sửa nhiều lần liên tiếp thì trigger gộp lại thành 1 thư.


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
    # Đánh dấu 1 thư là đã đọc (status = PROCESSED).
    # Chỉ đánh dấu nếu updated_at chưa đổi: nếu sự kiện bị sửa thêm
    # lần nữa trong lúc đang tạo vector thì thư vẫn là chưa đọc,
    # lần sau tạo lại (không bỏ sót lần sửa nào)
    sql = """
    UPDATE event_ai_sync_logs
    SET status = 'PROCESSED', processed_at = CURRENT_TIMESTAMP
    WHERE event_id = %(event_id)s AND updated_at = %(updated_at)s
    """
    run_update(sql, {"event_id": event_id, "updated_at": updated_at})


def count_unread_event_changes():
    # Đếm số thư chưa đọc (số sự kiện đang chờ tạo lại vector)
    sql = "SELECT COUNT(*) AS unread_count FROM event_ai_sync_logs WHERE status = 'PENDING'"
    row_list = run_query(sql, {})
    return row_list[0]["unread_count"]


def search_events_by_keyword(query_text, limit, only_not_ended):
    # Tìm sự kiện có chữ khớp với câu tìm kiếm (full-text search của PostgreSQL, không phân biệt dấu),
    # điểm khớp cao đứng trước.
    # Giống BM25 của Elasticsearch: sự kiện chỉ cần khớp ÍT NHẤT 1 từ, khớp càng nhiều từ thì điểm
    # càng cao. Nếu bắt khớp đủ mọi từ thì câu hỏi tự nhiên như
    # "cuối tuần muốn nghe nhạc nhẹ" gần như không ra kết quả.
    # Mỗi dòng kèm matched_words / word_count: khớp mấy từ trên tổng số từ của câu tìm
    # (cổng lọc liên quan dùng tỉ lệ này, xem recommend_service.py)
    word_list = []
    for raw_word in remove_accents(query_text).split():
        clean_word = ""
        for character in raw_word:
            if character.isalnum():
                clean_word = clean_word + character
        if clean_word != "" and clean_word not in word_list and len(word_list) < KEYWORD_MAX_WORDS:
            word_list.append(clean_word)
    if len(word_list) == 0:
        return []
    # websearch_to_tsquery hiểu chữ "or" giữa các từ: "dem or nhac or rock" (khớp ít nhất 1 từ)
    params = {
        "query_text": " or ".join(word_list),
        "word_count": len(word_list),
        "status_list": ACTIVE_EVENT_STATUS_LIST,
        "limit": limit,
    }
    # Đếm số từ khớp: cộng (khớp từ thứ i ? 1 : 0) cho từng từ, mỗi từ là 1 tham số
    matched_part_list = []
    for index in range(len(word_list)):
        params["word_" + str(index)] = word_list[index]
        matched_part_list.append(
            "(words @@ plainto_tsquery('simple', %(word_" + str(index) + ")s))::int"
        )

    # Chữ dùng để tìm của 1 sự kiện: tên + mô tả + thể loại + thành phố, đã bỏ dấu
    event_words = (
        "to_tsvector('simple', translate(normalize(e.name || ' ' || COALESCE(e.description, '')"
        f" || ' ' || c.name || ' ' || v.city, NFC), '{VIETNAMESE_ACCENTED}', '{VIETNAMESE_PLAIN}'))"
    )
    not_ended_condition = ""
    if only_not_ended == True:
        not_ended_condition = f"WHERE e.status = ANY(%(status_list)s) AND e.end_time > {NOW_UTC}"
    sql = f"""
    SELECT id,
           ts_rank(words, websearch_to_tsquery('simple', %(query_text)s)) AS keyword_score,
           {" + ".join(matched_part_list)} AS matched_words,
           %(word_count)s AS word_count
    FROM (
        SELECT e.id, {event_words} AS words
        FROM events e
        JOIN categories c ON c.id = e.categories_id
        JOIN venues v ON v.id = e.venues_id
        {not_ended_condition}
    ) AS event_text
    WHERE words @@ websearch_to_tsquery('simple', %(query_text)s)
    ORDER BY keyword_score DESC, id
    LIMIT %(limit)s
    """
    return run_query(sql, params)


def get_not_ended_event_ids(event_id_list):
    # Trong danh sách event_id, lấy ra các sự kiện CHƯA KẾT THÚC
    if len(event_id_list) == 0:
        return []
    sql = f"""
    SELECT id FROM events
    WHERE id = ANY(%(event_id_list)s)
      AND status = ANY(%(status_list)s)
      AND end_time > {NOW_UTC}
    """
    params = {"event_id_list": event_id_list, "status_list": ACTIVE_EVENT_STATUS_LIST}
    row_list = run_query(sql, params)
    id_list = []
    for row in row_list:
        id_list.append(row["id"])
    return id_list


def find_hot_events_in_db(skip_event_id_list, min_days, limit):
    # Sự kiện hot = số vé đã bán / số ngày đã mở bán, lấy top.
    # Chỉ lấy sự kiện CHƯA KẾT THÚC.
    # Vé đã bán = quantity - remaining_quantity - reserved_quantity (giống cách tính của backend)
    sql = f"""
    SELECT id, sold_ticket_count, selling_days, sold_ticket_count / selling_days AS hot_score
    FROM (
        SELECT
            e.id,
            SUM(tt.quantity - tt.remaining_quantity - tt.reserved_quantity) AS sold_ticket_count,
            GREATEST(
                EXTRACT(EPOCH FROM ({NOW_UTC} - MIN(tt.sale_start_time))) / 86400.0,
                %(min_days)s
            ) AS selling_days
        FROM events e
        JOIN ticket_types tt ON tt.events_id = e.id
        WHERE e.status = ANY(%(status_list)s)
          AND e.end_time > {NOW_UTC}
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


def get_upcoming_event_ids(skip_event_id_list, limit):
    # Các sự kiện CHƯA KẾT THÚC, sắp diễn ra trước đứng trước (dùng lấp chỗ trống
    # cho mục "Gợi ý cho bạn" khi user chưa có đủ sự kiện yêu thích / giống / hot)
    sql = f"""
    SELECT id FROM events
    WHERE status = ANY(%(status_list)s)
      AND end_time > {NOW_UTC}
      AND id <> ALL(%(skip_event_id_list)s::int[])
    ORDER BY start_time, id
    LIMIT %(limit)s
    """
    params = {
        "status_list": ACTIVE_EVENT_STATUS_LIST,
        "skip_event_id_list": skip_event_id_list,
        "limit": limit,
    }
    return [row["id"] for row in run_query(sql, params)]
