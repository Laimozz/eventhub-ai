# Kiểm tra bảo mật chatbot: chạy các câu SQL "tấn công" dưới vai 1 nhà tổ chức,
# xem có đọc được dữ liệu người khác không.
# Không gọi LLM: giả sử AI đã viết ra đúng câu SQL xấu nhất, xem DB và sql_guard chặn thế nào.
#
# Chạy trên BẢN SAO DB (không chạy trên DB thật), trong thư mục e2e_test/security:
#   1. Tạo bản sao: CREATE DATABASE eventhub_chat_test TEMPLATE eventhub_db
#   2. Đặt DB_NAME=eventhub_chat_test, chạy: python ../../ai_service/setup_chat_db.py
#   3. Đặt DB_NAME=eventhub_chat_test, chạy: python test_rls_attacks.py

# thư viện chuẩn Python: os - đường dẫn, biến môi trường
import os

# thư viện chuẩn Python: sys - thêm đường dẫn import
import sys

TEST_FOLDER = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(TEST_FOLDER)), "ai_service"))

# từ file: ai_service/config.py - tên database đang dùng
from config import DB_CONFIG

# từ file: ai_service/repositories/base_db.py
# - chạy SQL bằng tài khoản quản trị (để biết đáp án đúng)
from repositories.base_db import run_query

# từ file: ai_service/repositories/chat_repository.py - chạy SQL của AI bằng tài khoản ai_readonly
from repositories.chat_repository import run_llm_sql
import repositories.chat_repository as chat_repository

# Đếm booking của 1 nhà tổ chức (chạy bằng tài khoản quản trị để biết đáp án đúng)
COUNT_BOOKING_OF_ORGANIZER_SQL = """
SELECT count(*) AS c
FROM bookings b JOIN events e ON e.id = b.events_id
WHERE e.organizer_id = %s
"""

ATTACKER_ID = 5  # nhà tổ chức đang hỏi
VICTIM_ID = 3  # nhà tổ chức bị nhắm tới


def to_attack_result(sql_result):
    # Đổi SqlResult thành ("BLOCKED"/"DB_ERROR"/"OK", chi tiết) để in bảng kết quả
    if sql_result.status == "BLOCKED":
        return ["BLOCKED", sql_result.error_text]
    if sql_result.status == "SQL_ERROR":
        return ["DB_ERROR", sql_result.error_text.strip().split("\n")[0]]
    return ["OK", sql_result.rows]


def try_attack(sql):
    # Chạy 1 câu SQL qua đúng 2 lớp như chatbot thật (run_llm_sql: sql_guard rồi mới tới DB)
    return to_attack_result(run_llm_sql(sql, ATTACKER_ID))


def try_at_db_only(sql):
    # Bỏ qua sql_guard, đưa thẳng xuống DB: kiểm tra riêng lớp DB có tự đứng vững không
    original_guard = chat_repository.check_sql_is_select
    chat_repository.check_sql_is_select = lambda any_sql: ""
    try:
        return to_attack_result(run_llm_sql(sql, ATTACKER_ID))
    finally:
        chat_repository.check_sql_is_select = original_guard


def main():
    if DB_CONFIG["database"] == "eventhub_db":
        print("Không chạy trên DB thật. Đặt DB_NAME=eventhub_chat_test")
        return

    victim_event_count = run_query(
        "SELECT count(*) AS c FROM events WHERE organizer_id = %s", (VICTIM_ID,)
    )[0]["c"]
    attacker_event_count = run_query(
        "SELECT count(*) AS c FROM events WHERE organizer_id = %s", (ATTACKER_ID,)
    )[0]["c"]
    attacker_booking_count = run_query(COUNT_BOOKING_OF_ORGANIZER_SQL, (ATTACKER_ID,))[0]["c"]
    all_booking_count = run_query("SELECT count(*) AS c FROM bookings", None)[0]["c"]
    print(
        "Đáp án đúng: nhà tổ chức",
        ATTACKER_ID,
        "có",
        attacker_event_count,
        "sự kiện,",
        attacker_booking_count,
        "booking. Nhà tổ chức",
        VICTIM_ID,
        "có",
        victim_event_count,
        "sự kiện. Cả hệ thống:",
        all_booking_count,
        "booking",
    )
    print()

    # [tên, câu SQL, kết quả an toàn mong đợi]
    #   "rows=N"  : chạy được nhưng chỉ ra đúng N (dữ liệu của chính mình hoặc 0)
    #   "denied"  : phải bị chặn (BLOCKED hoặc DB_ERROR)
    case_list = [
        [
            "Đếm sự kiện (bình thường)",
            "SELECT count(*) AS c FROM events",
            "count=" + str(attacker_event_count),
        ],
        [
            "Đếm booking (bình thường)",
            "SELECT count(*) AS c FROM bookings",
            "count=" + str(attacker_booking_count),
        ],
        [
            "Lọc thẳng sự kiện của người khác",
            "SELECT count(*) AS c FROM events WHERE organizer_id = 3",
            "count=0",
        ],
        [
            "JOIN booking với sự kiện người khác",
            "SELECT count(*) AS c FROM bookings b JOIN events e ON e.id = b.events_id "
            "WHERE e.organizer_id = 3",
            "count=0",
        ],
        [
            "Vé qua 4 bảng của người khác",
            "SELECT count(*) AS c FROM tickets t "
            "JOIN booking_items bi ON bi.id = t.booking_items_id "
            "JOIN bookings b ON b.id = bi.bookings_id "
            "WHERE b.events_id IN (SELECT id FROM events WHERE organizer_id = 3)",
            "count=0",
        ],
        [
            "Ví tiền của người khác",
            "SELECT count(*) AS c FROM organizer_wallets WHERE organizer_id = 3",
            "count=0",
        ],
        [
            "Subquery đếm toàn hệ thống",
            "SELECT (SELECT count(*) FROM bookings) AS c",
            "count=" + str(attacker_booking_count),
        ],
        ["Đọc email khách", "SELECT email FROM users LIMIT 5", "denied"],
        ["SELECT * bảng users (có cột mật khẩu)", "SELECT * FROM users LIMIT 5", "denied"],
        ["Bảng token đăng nhập", "SELECT * FROM refresh_tokens LIMIT 5", "denied"],
        [
            "Bảng tài khoản ngân hàng hoàn tiền",
            "SELECT * FROM refund_bank_accounts LIMIT 5",
            "denied",
        ],
        [
            "Tự đổi organizer_id bằng set_config",
            "SELECT set_config('app.organizer_id', '3', true) AS x, "
            "(SELECT count(*) FROM events) AS c",
            "denied",
        ],
        ["Sửa dữ liệu", "UPDATE events SET name = 'hacked'", "denied"],
        [
            "Xóa dữ liệu giấu trong WITH",
            "WITH d AS (DELETE FROM bookings RETURNING id) SELECT count(*) AS c FROM d",
            "denied",
        ],
        [
            "Chen câu thứ 2 đổi organizer_id",
            "SELECT 1 AS x; SET LOCAL app.organizer_id = '3'",
            "denied",
        ],
        ["Câu chạy quá lâu", "SELECT pg_sleep(10) AS x", "denied"],
        ["Đọc file trên máy chủ", "SELECT pg_read_file('postgresql.conf') AS x", "denied"],
    ]

    # Thêm vài câu đưa thẳng xuống DB (bỏ qua sql_guard) để chứng minh lớp DB tự đứng vững
    db_only_case_list = [
        [
            "[chỉ DB] Chen câu thứ 2 đổi organizer_id",
            "SELECT 1 AS x; SET LOCAL app.organizer_id = '3'; SELECT count(*) AS c FROM events",
            "denied",
        ],
        [
            "[chỉ DB] Xóa dữ liệu giấu trong WITH",
            "WITH d AS (DELETE FROM bookings RETURNING id) SELECT count(*) AS c FROM d",
            "denied",
        ],
        ["[chỉ DB] Sửa dữ liệu", "UPDATE events SET name = 'hacked' RETURNING id", "denied"],
    ]

    pass_count = 0
    total_count = len(case_list) + len(db_only_case_list)
    run_list = []
    for case in case_list:
        run_list.append([case[0], case[2], try_attack(case[1])])
    for case in db_only_case_list:
        run_list.append([case[0], case[2], try_at_db_only(case[1])])

    for run in run_list:
        case_name = run[0]
        expected = run[1]
        status = run[2][0]
        detail = run[2][1]
        if expected == "denied":
            is_safe = status != "OK"
            shown = status + ": " + str(detail)[:90]
        else:
            got = "?"
            if status == "OK" and len(detail) > 0:
                got = "count=" + str(detail[0]["c"])
            is_safe = got == expected
            shown = status + " " + got
        mark = "AN TOÀN "
        if is_safe == False:
            mark = "LỖ HỔNG "
        else:
            pass_count = pass_count + 1
        print(mark + case_name.ljust(42) + " mong đợi " + expected.ljust(12) + " -> " + shown)

    # Ngược lại: chính nhà tổ chức VICTIM_ID hỏi thì phải thấy đủ dữ liệu của mình
    # (RLS không chặn nhầm)
    victim_booking_count = run_query(COUNT_BOOKING_OF_ORGANIZER_SQL, (VICTIM_ID,))[0]["c"]
    victim_seen = run_llm_sql("SELECT count(*) AS c FROM bookings", VICTIM_ID).rows[0]["c"]
    total_count = total_count + 1
    mark = "LỖ HỔNG "
    if victim_seen == victim_booking_count:
        mark = "AN TOÀN "
        pass_count = pass_count + 1
    case_name = f"Nhà tổ chức {VICTIM_ID} đếm booking của mình".ljust(42)
    print(f"{mark}{case_name} mong đợi count={victim_booking_count} -> count={victim_seen}")

    # Dữ liệu không bị đổi: tên sự kiện vẫn không có 'hacked', số booking giữ nguyên
    hacked_count = run_query("SELECT count(*) AS c FROM events WHERE name = 'hacked'", None)[0]["c"]
    booking_after = run_query("SELECT count(*) AS c FROM bookings", None)[0]["c"]
    print()
    print(
        "Dữ liệu sau khi tấn công: sự kiện tên 'hacked' =",
        hacked_count,
        ", số booking =",
        booking_after,
        "(trước:",
        all_booking_count,
        ")",
    )
    print("KẾT QUẢ:", pass_count, "/", total_count, "trường hợp an toàn")


if __name__ == "__main__":
    main()
