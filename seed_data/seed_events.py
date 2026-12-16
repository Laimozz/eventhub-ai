# Seed lại dữ liệu sự kiện cho phần tìm kiếm và gợi ý. Chạy (trong thư mục seed_data):
#   python seed_events.py
#
# Làm 3 việc trong 1 transaction (lỗi giữa chừng thì không đổi gì):
#   1. Gộp thể loại trùng, sửa sự kiện gán sai thể loại / địa điểm, thay ảnh đã chết
#   2. Viết lại mô tả quá ngắn của các sự kiện sắp diễn ra
#   3. Thêm các sự kiện trong upcoming_events.py. Chạy lại thì dời ngày theo hôm nay, không thêm trùng
# KHÔNG xóa người dùng, đơn đặt vé, thanh toán. Sự kiện đã có người đặt vé thì không bị dời ngày.
# Sự kiện vừa đổi được ghi vào event_ai_sync_logs, AI service đang chạy tự tạo lại vector.
import os
import sys
from datetime import datetime, timedelta, timezone

import psycopg2

SEED_FOLDER = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(SEED_FOLDER), "ai_service"))

from config import DB_CONFIG
from upcoming_events import UPCOMING_EVENT_LIST

PHOTO_URL = "https://images.unsplash.com/photo-{}?auto=format&fit=crop&w={}&q=75"
ADMIN_USER_ID = 24

# {tên thể loại trùng: tên thể loại giữ lại}
DUPLICATE_CATEGORY = {
    "Công nghệ": "Công nghệ & Hội thảo",
    "Kinh doanh": "Kinh doanh & Khởi nghiệp",
    "Nghệ thuật": "Nghệ thuật & Triển lãm",
}
# {tên sự kiện: thể loại đúng}
RIGHT_CATEGORY = {
    "Vietnam Tech & AI Summit 2024": "Công nghệ & Hội thảo",
    "Vietnam Innovation & Startup Showcase 2025": "Kinh doanh & Khởi nghiệp",
    "Lễ Hội Ẩm Thực Đường Phố Mùa Hè 2025": "Ẩm thực & Lễ hội văn hóa",
}
# {tên sự kiện: id địa điểm đúng với nội dung}
RIGHT_VENUE = {
    "VnExpress Marathon Marvelous Nha Trang 2026": 15,
    "Đêm Nhạc Trịnh Công Sơn: Biển Nhớ 2025": 7,
}
# {ảnh đã bị Unsplash xóa: ảnh thay thế}
DEAD_PHOTO = {
    "1677442136019-21780efad99a": "1620712943543-bcc4688e7485",
    "1579783902614-a3fb3927b675": "1541961017774-22349e4a1262",
    "1556742049-0a67c5574f73": "1460925895917-afdab827c52f",
}
# {tên sự kiện: mô tả mới}
BETTER_DESCRIPTION = {
    "Đêm nhạc Thành phố lên đèn": "Đêm nhạc pop và acoustic giữa trung tâm Sài Gòn cùng các ca sĩ trẻ, hát những bản tình ca và ca khúc pop Việt được yêu thích. Khán giả được giao lưu và chụp ảnh với nghệ sĩ.",
    "Vietnam AI & Developer Day": "Hội thảo trí tuệ nhân tạo ứng dụng và phát triển phần mềm: chatbot, tích hợp mô hình AI vào sản phẩm, công cụ lập trình mới. Dành cho lập trình viên và sinh viên IT.",
    "Startup Connect Việt Nam": "Buổi kết nối nhà sáng lập startup, doanh nghiệp và nhà đầu tư: tọa đàm gọi vốn, networking và tư vấn mô hình kinh doanh cho người mới khởi nghiệp.",
    "Ngày hội Robot học đường": "Sân chơi khoa học STEM cho học sinh: lắp ráp robot, gắn cảm biến và lập trình robot chạy theo vạch. Làm việc nhóm cùng kỹ sư hướng dẫn, hợp cho trẻ em và phụ huynh.",
    "Chợ phiên Thiết kế Việt": "Phiên chợ của các thương hiệu thiết kế nhỏ: đồ thủ công, thời trang, trang sức, đồ trang trí nhà cửa. Kèm buổi chia sẻ cách xây dựng thương hiệu cho người mới kinh doanh.",
    "Xưởng viết Những lá thư": "Workshop viết văn: tập viết tản văn, thư tay và truyện ngắn, đọc bản thảo cùng nhóm tác giả trẻ. Không gian yên tĩnh cho người yêu văn học và sáng tác.",
    "Đêm quan sát bầu trời": "Đêm ngắm sao và thiên văn học ở ngoại ô Đà Nẵng: nhận diện chòm sao, quan sát Mặt Trăng, Sao Mộc qua kính thiên văn và nghe kể chuyện vũ trụ.",
    "Đi bộ ven sông Hàn": "Hành trình đi bộ nhẹ nhàng 6km theo nhóm dọc sông Hàn, ngắm cầu Rồng, chụp ảnh phong cảnh và làm quen bạn mới. Phù hợp mọi lứa tuổi.",
    "Sân khấu Ban nhạc trẻ": "Đêm nhạc của các ban nhạc sinh viên, trình diễn sáng tác đầu tay theo phong cách indie, pop rock. Không khí trẻ trung, sôi động cho người yêu nhạc mới.",
}


def get_category_id(cursor, category_name):
    cursor.execute("SELECT id FROM categories WHERE name = %s", (category_name,))
    row = cursor.fetchone()
    return None if row is None else row[0]


def mark_changed(cursor, event_id_list, action_type):
    # Báo cho AI service tạo lại vector (cùng cách ghi với AiOutboxService của backend)
    for event_id in event_id_list:
        cursor.execute(
            """INSERT INTO event_ai_sync_logs (event_id, action_type, status, edit_count, updated_at)
               VALUES (%s, %s, 'PENDING', 1, CURRENT_TIMESTAMP AT TIME ZONE 'UTC')
               ON CONFLICT (event_id) DO UPDATE SET action_type = EXCLUDED.action_type,
                   status = 'PENDING', edit_count = event_ai_sync_logs.edit_count + 1,
                   updated_at = EXCLUDED.updated_at""",
            (event_id, action_type),
        )


def run_event_update(cursor, set_sql, where_sql, sql_params, changed_id_set):
    cursor.execute(
        f"UPDATE events SET {set_sql}, version = version + 1 WHERE {where_sql} RETURNING id",
        sql_params,
    )
    for row in cursor.fetchall():
        changed_id_set.add(row[0])


def fix_old_events(cursor):
    changed_id_set = set()
    for wrong_name, right_name in DUPLICATE_CATEGORY.items():
        wrong_id = get_category_id(cursor, wrong_name)
        if wrong_id is not None:
            run_event_update(
                cursor,
                "categories_id = %s",
                "categories_id = %s",
                (get_category_id(cursor, right_name), wrong_id),
                changed_id_set,
            )
            cursor.execute("DELETE FROM categories WHERE id = %s", (wrong_id,))
    for event_name, category_name in RIGHT_CATEGORY.items():
        category_id = get_category_id(cursor, category_name)
        run_event_update(
            cursor,
            "categories_id = %s",
            "name = %s AND categories_id <> %s",
            (category_id, event_name, category_id),
            changed_id_set,
        )
    for event_name, venue_id in RIGHT_VENUE.items():
        run_event_update(
            cursor,
            "venues_id = %s",
            "name = %s AND venues_id <> %s",
            (venue_id, event_name, venue_id),
            changed_id_set,
        )
    for event_name, description in BETTER_DESCRIPTION.items():
        run_event_update(
            cursor,
            "description = %s",
            "name = %s AND description <> %s",
            (description, event_name, description),
            changed_id_set,
        )
    for table_name, column_name in [
        ("events", "thumbnail_image_url"),
        ("events", "banner_image_url"),
        ("ticket_types", "image_url"),
    ]:
        for dead_photo, new_photo in DEAD_PHOTO.items():
            cursor.execute(
                f"UPDATE {table_name} SET {column_name} = REPLACE({column_name}, %s, %s)"
                f" WHERE {column_name} LIKE %s",
                (dead_photo, new_photo, "%" + dead_photo + "%"),
            )
    mark_changed(cursor, sorted(changed_id_set), "UPDATE")
    return len(changed_id_set)


def seed_one_event(cursor, event_data):
    # Trả về "thêm mới", "dời ngày" hoặc "giữ nguyên"
    (name, category_id, venue_id, organizer_id, day_offset, start_hour) = event_data[:6]
    (hour_count, price, photo_id, guest_text, description) = event_data[6:]
    now_utc = datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)
    # DB lưu giờ UTC, giờ trong danh sách là giờ Việt Nam (UTC+7)
    today_vn = (now_utc + timedelta(hours=7)).replace(hour=0, minute=0, second=0)
    start_time = today_vn + timedelta(days=day_offset, hours=start_hour - 7)
    end_time = start_time + timedelta(hours=hour_count)

    cursor.execute(
        """SELECT id, EXISTS (SELECT 1 FROM bookings b WHERE b.events_id = e.id)
           FROM events e WHERE name = %s AND organizer_id = %s""",
        (name, organizer_id),
    )
    old_row = cursor.fetchone()
    if old_row is not None:
        event_id, has_booking = old_row
        if has_booking:
            return "giữ nguyên"
        cursor.execute(
            """UPDATE events SET start_time = %s, end_time = %s, description = %s,
               status = 'APPROVED', version = version + 1 WHERE id = %s""",
            (start_time, end_time, description, event_id),
        )
        cursor.execute(
            "UPDATE ticket_types SET sale_end_time = %s WHERE events_id = %s", (start_time, event_id)
        )
        mark_changed(cursor, [event_id], "UPDATE")
        return "dời ngày"

    cursor.execute("SELECT capacity FROM venues WHERE id = %s", (venue_id,))
    ticket_count = min(cursor.fetchone()[0], 1000)
    cursor.execute(
        """INSERT INTO events (organizer_id, reviewed_by, venues_id, categories_id, name, description,
               thumbnail_image_url, banner_image_url, start_time, end_time, status,
               reviewed_at, created_at, updated_at)
           VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 'APPROVED', %s, %s, %s) RETURNING id""",
        (organizer_id, ADMIN_USER_ID, venue_id, category_id, name, description)
        + (PHOTO_URL.format(photo_id, 800), PHOTO_URL.format(photo_id, 1600))
        + (start_time, end_time, now_utc, now_utc - timedelta(days=2), now_utc),
    )
    event_id = cursor.fetchone()[0]

    # Sự kiện miễn phí 1 loại vé, sự kiện có phí 2 loại vé
    ticket_list = [("Vé miễn phí", "Vé vào cửa miễn phí.", 0, ticket_count)]
    if price > 0:
        vip_count = ticket_count // 5
        ticket_list = [
            ("Vé Tiêu chuẩn", "Vé vào cửa, tham gia các hoạt động chính.", price, ticket_count - vip_count),
            ("Vé VIP", "Khu vực ưu tiên và quà tặng từ ban tổ chức.", price * 2, vip_count),
        ]
    for ticket_name, ticket_text, ticket_price, quantity in ticket_list:
        cursor.execute(
            """INSERT INTO ticket_types (events_id, name, description, image_url, price, quantity,
                   reserved_quantity, remaining_quantity, sale_start_time, sale_end_time, status)
               VALUES (%s, %s, %s, %s, %s, %s, 0, %s, %s, %s, 'ACTIVE')""",
            (event_id, ticket_name, ticket_text, PHOTO_URL.format(photo_id, 800), ticket_price)
            + (quantity, quantity, now_utc - timedelta(days=1), start_time),
        )
    for guest_item in guest_text.split(";"):
        guest_name, guest_role = guest_item.split("/")
        cursor.execute(
            "INSERT INTO event_guests (events_id, name, role) VALUES (%s, %s, %s)",
            (event_id, guest_name, guest_role),
        )
    mark_changed(cursor, [event_id], "INSERT")
    return "thêm mới"


def main():
    connection = psycopg2.connect(**DB_CONFIG)
    # with connection: tự commit khi xong, tự rollback khi lỗi
    with connection, connection.cursor() as cursor:
        print("Sự kiện cũ được sửa:", fix_old_events(cursor))
        result_count = {}
        for event_data in UPCOMING_EVENT_LIST:
            result_name = seed_one_event(cursor, event_data)
            result_count[result_name] = result_count.get(result_name, 0) + 1
        print("Sự kiện sắp diễn ra:", result_count)
    connection.close()


if __name__ == "__main__":
    main()
