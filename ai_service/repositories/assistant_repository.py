# Tầng SQL của trợ lý hỏi đáp (bong bóng chat cho khách hàng, nhân viên, admin):
# cuộc trò chuyện của trợ lý và dữ liệu gửi kèm cho Gemini theo vai trò.
# Nghiệp vụ ở services/assistant_service.py, controller ở routers/assistant_router.py.
#
# Mọi câu SQL do code viết sẵn, id người dùng lấy từ JWT và truyền qua tham số %(...)s.
# Chữ người dùng gõ KHÔNG bao giờ được ghép vào câu SQL.

# từ file: repositories/base_db.py - hàm chạy SQL dùng chung, giờ UTC
from repositories.base_db import run_query, run_update, run_insert, NOW_UTC

# Cuộc trò chuyện của trợ lý: source = 'AI_SERVICE', owner_role = vai trò của người dùng.
# (Trang "Trợ lý dữ liệu AI" của nhà tổ chức dùng owner_role = 'ORGANIZER' nên không lẫn.)
CONVERSATION_COLUMNS = """
    id, title, created_at AS "createdAt", updated_at AS "updatedAt"
"""


def create_conversation(user_id: int, role_name: str, title_text: str) -> int:
    sql_text: str = f"""
    INSERT INTO ai_conversations (users_id, owner_role, source, title, created_at, updated_at)
    VALUES (%(user_id)s, %(role)s, 'AI_SERVICE', %(title)s, {NOW_UTC}, {NOW_UTC})
    RETURNING id
    """
    return run_insert(
        sql_text,
        {
            "user_id": user_id,
            "role": role_name,
            "title": title_text,
        },
    )


def get_conversation(conversation_id: int, user_id: int, role_name: str) -> dict | None:
    # 1 cuộc trò chuyện, chỉ khi đúng là của người này (không có thì trả None)
    sql_text: str = f"""
    SELECT {CONVERSATION_COLUMNS} FROM ai_conversations
    WHERE id = %(conversation_id)s AND users_id = %(user_id)s
      AND owner_role = %(role)s AND source = 'AI_SERVICE'
    """
    sql_params: dict[str, object] = {
        "conversation_id": conversation_id,
        "user_id": user_id,
        "role": role_name,
    }
    row_list: list[dict] = run_query(sql_text, sql_params)
    if len(row_list) == 0:
        return None
    return row_list[0]


def get_conversations(user_id: int, role_name: str, row_limit: int) -> list[dict]:
    sql_text: str = f"""
    SELECT {CONVERSATION_COLUMNS} FROM ai_conversations
    WHERE users_id = %(user_id)s AND owner_role = %(role)s AND source = 'AI_SERVICE'
    ORDER BY updated_at DESC, id DESC
    LIMIT %(limit)s
    """
    return run_query(
        sql_text,
        {
            "user_id": user_id,
            "role": role_name,
            "limit": row_limit,
        },
    )


def get_messages(conversation_id: int, row_limit: int) -> list[dict]:
    # `limit` tin nhắn mới nhất, xếp cũ -> mới
    sql_text: str = """
    SELECT id, role, content, created_at AS "createdAt"
    FROM ai_messages WHERE ai_conversations_id = %(conversation_id)s
    ORDER BY id DESC LIMIT %(limit)s
    """
    row_list: list[dict] = run_query(
        sql_text,
        {
            "conversation_id": conversation_id,
            "limit": row_limit,
        },
    )
    row_list.reverse()
    return row_list


def get_message(message_id: int) -> dict:
    sql_text: str = (
        'SELECT id, role, content, created_at AS "createdAt" FROM ai_messages WHERE id = %(id)s'
    )
    return run_query(sql_text, {"id": message_id})[0]


def delete_conversation(conversation_id: int) -> None:
    # Xóa tin nhắn rồi xóa cuộc trò chuyện (dòng token trong ai_usage tự bỏ liên kết, V18)
    run_update(
        "DELETE FROM ai_messages WHERE ai_conversations_id = %(id)s", {"id": conversation_id}
    )
    run_update("DELETE FROM ai_conversations WHERE id = %(id)s", {"id": conversation_id})


def get_tokens_used_today(user_id: int) -> int:
    # Token đã dùng từ 0 giờ hôm nay (giờ Việt Nam)
    sql_text: str = f"""
    SELECT COALESCE(SUM(input_tokens + output_tokens), 0) AS used
    FROM ai_usage
    WHERE users_id = %(user_id)s
      AND created_at >= date_trunc('day', {NOW_UTC} + INTERVAL '7 hours') - INTERVAL '7 hours'
    """
    return int(run_query(sql_text, {"user_id": user_id})[0]["used"])


# --------------------------------------------------------------------------------------------
# Dữ liệu gửi kèm cho Gemini
# --------------------------------------------------------------------------------------------


def get_upcoming_events(row_limit: int) -> list[int]:
    # Sự kiện sắp diễn ra còn bán vé (dùng khi câu hỏi không nhắc tới sự kiện cụ thể nào)
    sql_text: str = f"""
    SELECT e.id FROM events e
    WHERE e.status = 'APPROVED' AND e.start_time > {NOW_UTC}
      AND EXISTS (SELECT 1 FROM ticket_types t WHERE t.events_id = e.id AND t.status = 'ACTIVE'
                  AND {NOW_UTC} >= t.sale_start_time AND {NOW_UTC} < t.sale_end_time
                  AND t.remaining_quantity > 0)
    ORDER BY e.start_time, e.id
    LIMIT %(limit)s
    """
    event_id_list: list[int] = []
    row_data: dict
    for row_data in run_query(sql_text, {"limit": row_limit}):
        event_id_list.append(row_data["id"])
    return event_id_list


def get_ticket_types(event_id_list: list[int]) -> list[dict]:
    # Các loại vé của các sự kiện, kèm tình trạng bán (giống backend)
    if len(event_id_list) == 0:
        return []
    sql_text: str = f"""
    SELECT tt.events_id AS event_id, tt.name, tt.price, tt.remaining_quantity,
        tt.sale_start_time, tt.sale_end_time,
        CASE WHEN e.start_time <= {NOW_UTC} THEN 'SALES_ENDED'
             WHEN e.status <> 'APPROVED' OR tt.status <> 'ACTIVE' THEN 'UNAVAILABLE'
             WHEN tt.sale_start_time > {NOW_UTC} THEN 'NOT_ON_SALE'
             WHEN tt.sale_end_time <= {NOW_UTC} THEN 'SALES_ENDED'
             WHEN tt.remaining_quantity <= 0 THEN 'SOLD_OUT'
             ELSE 'ON_SALE' END AS sales_status
    FROM ticket_types tt JOIN events e ON e.id = tt.events_id
    WHERE tt.events_id = ANY(%(event_id_list)s)
    ORDER BY tt.events_id, tt.price, tt.id
    LIMIT 60
    """
    return run_query(sql_text, {"event_id_list": event_id_list})


def get_my_recent_bookings(user_id: int, row_limit: int) -> list[dict]:
    # Đơn đặt vé gần nhất của CHÍNH người dùng (users_id lấy từ JWT)
    sql_text: str = """
    SELECT b.id, e.id AS event_id, e.name AS event_name, e.start_time, b.total_amount,
        b.status, b.expired_at, b.created_at,
        (SELECT COUNT(*) FROM tickets t JOIN booking_items bi ON bi.id = t.booking_items_id
         WHERE bi.bookings_id = b.id) AS ticket_count,
        (SELECT MAX(r.status) FROM refunds r JOIN payments p ON p.id = r.payments_id
         WHERE p.bookings_id = b.id) AS refund_status
    FROM bookings b JOIN events e ON e.id = b.events_id
    WHERE b.users_id = %(user_id)s
    ORDER BY b.id DESC
    LIMIT %(limit)s
    """
    return run_query(
        sql_text,
        {
            "user_id": user_id,
            "limit": row_limit,
        },
    )


def get_staff_events(user_id: int) -> list[dict]:
    # Sự kiện nhân viên được phân công (chỉ số lượng vé / check-in, không có thông tin khách)
    sql_text: str = """
    SELECT e.id, e.name, e.start_time, e.end_time, e.status, v.city, v.address,
        (SELECT COUNT(*) FROM tickets t JOIN booking_items bi ON bi.id = t.booking_items_id
         JOIN bookings b ON b.id = bi.bookings_id
         WHERE b.events_id = e.id AND b.status = 'PAID') AS issued_tickets,
        (SELECT COUNT(*) FROM tickets t JOIN booking_items bi ON bi.id = t.booking_items_id
         JOIN bookings b ON b.id = bi.bookings_id
         WHERE b.events_id = e.id AND b.status = 'PAID' AND t.status = 'USED') AS checked_in_tickets
    FROM events e JOIN venues v ON v.id = e.venues_id
    WHERE EXISTS (SELECT 1 FROM event_staffs es WHERE es.events_id = e.id
                  AND es.staff_id = %(user_id)s AND es.status = 'ACTIVE')
    ORDER BY e.start_time DESC
    LIMIT 12
    """
    return run_query(sql_text, {"user_id": user_id})


def get_admin_overview() -> dict:
    sql_text: str = """
    SELECT (SELECT COUNT(*) FROM users) AS total_users,
        (SELECT COUNT(*) FROM events) AS total_events,
        (SELECT COUNT(*) FROM events WHERE status = 'PENDING_APPROVAL') AS events_pending_review,
        (SELECT COUNT(*) FROM withdrawal_requests WHERE status = 'PENDING') AS pending_withdrawals,
        (SELECT COUNT(*) FROM refunds WHERE status = 'WAITING') AS pending_refunds,
        (SELECT COALESCE(SUM(amount), 0) FROM payments WHERE status = 'SUCCESS') AS gross_revenue,
        (SELECT COALESCE(SUM(amount), 0) FROM refunds WHERE status = 'COMPLETED') AS refunded_amount
    """
    return run_query(sql_text, None)[0]


def get_admin_counts() -> dict:
    return {
        "eventCounts": run_query(
            "SELECT status, COUNT(*) AS total FROM events GROUP BY status", None
        ),
        "userCounts": run_query(
            "SELECT role, status, COUNT(*) AS total FROM users GROUP BY role, status", None
        ),
        "pendingEvents": run_query(
            """SELECT id, name, start_time, created_at FROM events
               WHERE status = 'PENDING_APPROVAL' ORDER BY created_at, id LIMIT 10""",
            None,
        ),
    }
