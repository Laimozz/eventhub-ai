# Đọc / ghi điểm yêu thích của user trong PostgreSQL (tài khoản backend DB_CONFIG).
#   - Worker ghi: cứ SCORE_SAVE_SECONDS giây 1 lần, chỉ ghi dòng điểm đã thay đổi,
#     gom tất cả vào 1 giao dịch.
#   - API gợi ý chỉ đọc.
# Bảng nào ứng với class nào: xem đầu file schemas/score_schema.py

# thư viện chuẩn Python: json - đổi danh sách phiên gợi ý (dict) thành chuỗi JSON để lưu cột JSONB
import json

# thư viện: psycopg2 - kết nối PostgreSQL
import psycopg2

# thư viện: psycopg2 - execute_values gom nhiều dòng vào 1 câu INSERT (nhanh hơn INSERT từng dòng)
from psycopg2.extras import execute_values

# từ file: repositories/base_db.py - chạy 1 câu SELECT, chạy 1 câu SQL thay đổi dữ liệu
from repositories.base_db import run_query, run_update

# từ file: config.py - thông tin kết nối DB
from config import DB_CONFIG

# từ file: schemas/score_schema.py - cấu trúc điểm của user
from schemas.score_schema import UserScoreData, ScoreItem

# ====== Hằng số chỉ dùng trong file này ======
SCORE_INSERT_PAGE_SIZE = 1000  # 1 câu INSERT điểm chứa tối đa 1000 dòng

# Thời gian lưu dạng số giây tính từ 1970 (giống time.time() trong Python),
# để đọc ra là dùng ngay cho công thức điểm, không phải đổi qua lại kiểu ngày giờ.
CREATE_SCORE_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS user_event_scores (
    user_id           BIGINT           NOT NULL,
    event_id          BIGINT           NOT NULL,
    score_value       DOUBLE PRECISION NOT NULL,
    score_time        DOUBLE PRECISION NOT NULL,
    bought            BOOLEAN          NOT NULL DEFAULT FALSE,
    bought_time       DOUBLE PRECISION,
    view_window_start DOUBLE PRECISION,
    view_window_best  DOUBLE PRECISION,
    PRIMARY KEY (user_id, event_id)
);

CREATE TABLE IF NOT EXISTS user_score_states (
    user_id         BIGINT      PRIMARY KEY,
    last_batch_name VARCHAR(64) NOT NULL DEFAULT '',
    sessions        JSONB       NOT NULL DEFAULT '{}'
);
"""


def create_score_tables() -> None:
    # Tạo 2 bảng điểm nếu chưa có (worker gọi 1 lần lúc bật)
    # Nhận: không nhận gì
    # Trả về: không trả gì
    run_update(CREATE_SCORE_TABLE_SQL, None)


def make_score_item(row: dict) -> ScoreItem:
    # Đổi 1 dòng của bảng user_event_scores thành ScoreItem.
    # Cột nào NULL thì không đưa vào ScoreItem (giống lúc chưa có trường đó)
    # Nhận: 1 dòng kết quả SELECT (dict)
    # Trả về: ScoreItem
    score_item = ScoreItem(value=row["score_value"], time=row["score_time"], bought=row["bought"])
    if row["bought_time"] is not None:
        score_item["bought_time"] = row["bought_time"]
    if row["view_window_start"] is not None:
        score_item["view_window_start"] = row["view_window_start"]
        score_item["view_window_best"] = row["view_window_best"]
    return score_item


def read_user_score_data_list(user_id_list: list[int]) -> dict[int, UserScoreData]:
    # Đọc điểm của nhiều user cùng lúc (2 câu SELECT cho cả danh sách, không đọc từng user)
    # Nhận: danh sách user_id
    # Trả về: dict user_id -> UserScoreData (user chưa có điểm thì trả về dữ liệu rỗng)

    # --- Bước 1: user nào cũng có sẵn dữ liệu rỗng ---
    user_data_by_id = {}
    for user_id in user_id_list:
        user_data_by_id[user_id] = UserScoreData(
            user_id=user_id, last_batch_name="", scores={}, sessions={}
        )

    # --- Bước 2: đọc lô cuối đã tính và các phiên gợi ý đang mở ---
    state_sql = """
        SELECT user_id, last_batch_name, sessions
        FROM user_score_states
        WHERE user_id = ANY(%s)
    """
    state_row_list = run_query(state_sql, (user_id_list,))
    for row in state_row_list:
        user_data = user_data_by_id[row["user_id"]]
        user_data["last_batch_name"] = row["last_batch_name"]
        # Cột JSONB được psycopg2 tự đổi thành dict
        user_data["sessions"] = row["sessions"]

    # --- Bước 3: đọc điểm từng sự kiện ---
    score_sql = """
        SELECT user_id, event_id, score_value, score_time, bought,
               bought_time, view_window_start, view_window_best
        FROM user_event_scores
        WHERE user_id = ANY(%s)
    """
    score_row_list = run_query(score_sql, (user_id_list,))
    for row in score_row_list:
        user_data = user_data_by_id[row["user_id"]]
        user_data["scores"][str(row["event_id"])] = make_score_item(row)

    return user_data_by_id


def make_score_row_dict(user_data: UserScoreData) -> dict[str, tuple]:
    # Đổi điểm của 1 user trên RAM thành các dòng của bảng user_event_scores
    # Nhận: UserScoreData
    # Trả về: dict event_id (chuỗi) -> 1 dòng (tuple đúng thứ tự cột của bảng)
    user_id = user_data["user_id"]
    row_dict = {}
    for event_key in user_data["scores"]:
        score_item = user_data["scores"][event_key]
        # dict.get: trường nào không có thì lấy None (lưu NULL)
        row_dict[event_key] = (
            user_id,
            int(event_key),
            score_item["value"],
            score_item["time"],
            score_item.get("bought", False),
            score_item.get("bought_time"),
            score_item.get("view_window_start"),
            score_item.get("view_window_best"),
        )
    return row_dict


def make_state_row(user_data: UserScoreData) -> tuple:
    # Đổi lô cuối đã tính và các phiên gợi ý của 1 user thành 1 dòng của bảng user_score_states
    # Nhận: UserScoreData
    # Trả về: 1 dòng (user_id, last_batch_name, sessions dạng chuỗi JSON)
    # hàm thư viện json: đổi dict phiên gợi ý thành chuỗi JSON
    return (user_data["user_id"], user_data["last_batch_name"], json.dumps(user_data["sessions"]))


def save_score_changes(
    changed_row_list: list[tuple], deleted_key_list: list[tuple], state_row_list: list[tuple]
) -> None:
    # Ghi các thay đổi điểm trong 1 giao dịch:
    #   thêm / sửa dòng điểm đã đổi -> xóa dòng điểm đã bị dọn -> cập nhật lô cuối đã tính.
    # Lỗi giữa chừng thì không lưu gì cả (DB tự hủy giao dịch), file lô vẫn nằm trong pending,
    # worker tính lại sau, nên không mất log và không cộng điểm 2 lần.
    # Nhận: các dòng điểm mới hoặc đã đổi, các cặp (user_id, event_id) cần xóa,
    #       các dòng trạng thái của user
    # Trả về: không trả gì
    upsert_score_sql = """
        INSERT INTO user_event_scores (user_id, event_id, score_value, score_time, bought,
                                       bought_time, view_window_start, view_window_best)
        VALUES %s
        ON CONFLICT (user_id, event_id) DO UPDATE
        SET score_value = EXCLUDED.score_value,
            score_time = EXCLUDED.score_time,
            bought = EXCLUDED.bought,
            bought_time = EXCLUDED.bought_time,
            view_window_start = EXCLUDED.view_window_start,
            view_window_best = EXCLUDED.view_window_best
    """
    delete_score_sql = """
        DELETE FROM user_event_scores AS score
        USING (VALUES %s) AS removed (user_id, event_id)
        WHERE score.user_id = removed.user_id AND score.event_id = removed.event_id
    """
    save_state_sql = """
        INSERT INTO user_score_states (user_id, last_batch_name, sessions)
        VALUES %s
        ON CONFLICT (user_id) DO UPDATE
        SET last_batch_name = EXCLUDED.last_batch_name, sessions = EXCLUDED.sessions
    """

    # Cần nhiều câu SQL trong cùng 1 giao dịch nên tự mở kết nối, không dùng run_update
    # hàm thư viện psycopg2: mở kết nối tới DB
    connection = psycopg2.connect(**DB_CONFIG)
    try:
        with connection.cursor() as cursor:
            # hàm thư viện psycopg2: gom nhiều dòng vào 1 câu SQL, mỗi câu tối đa page_size dòng
            if len(changed_row_list) > 0:
                execute_values(
                    cursor, upsert_score_sql, changed_row_list, page_size=SCORE_INSERT_PAGE_SIZE
                )
            if len(deleted_key_list) > 0:
                execute_values(
                    cursor, delete_score_sql, deleted_key_list, page_size=SCORE_INSERT_PAGE_SIZE
                )
            if len(state_row_list) > 0:
                execute_values(
                    cursor, save_state_sql, state_row_list, page_size=SCORE_INSERT_PAGE_SIZE
                )
        # hàm thư viện psycopg2: lưu thay đổi (cả 3 câu SQL cùng được lưu)
        connection.commit()
    finally:
        # hàm thư viện psycopg2: đóng kết nối (chưa commit thì mọi thay đổi bị hủy)
        connection.close()
