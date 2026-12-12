# InteractionScoreRepository: đọc / ghi điểm yêu thích của user trong PostgreSQL
# (tài khoản backend DB_CONFIG).
#   - API gợi ý đọc điểm 1 user: get_user_event_scores -> list UserEventScore
#   - Worker ghi: cứ SCORE_SAVE_SECONDS giây 1 lần, chỉ ghi dòng điểm đã thay đổi,
#     gom tất cả vào 1 giao dịch.
#   - API gợi ý chỉ đọc.
# Bảng nào ứng với class nào: xem đầu file models/user_score_model.py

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

# từ file: models/user_score_model.py - cấu trúc điểm của user
from models.user_score_model import UserScoreState, UserEventScore

# ====== Hằng số chỉ dùng trong file này ======
SCORE_INSERT_PAGE_SIZE = 1000  # 1 câu INSERT điểm chứa tối đa 1000 dòng

# Thời gian lưu dạng số giây tính từ 1970 (giống time.time() trong Python),
# để đọc ra là dùng ngay cho công thức điểm, không phải đổi qua lại kiểu ngày giờ.
# Định nghĩa giống migration V19 của backend: khóa ngoại tới users / events,
# xóa user hoặc sự kiện thì điểm của họ tự xóa theo (ON DELETE CASCADE).
CREATE_SCORE_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS user_event_scores (
    user_id           INTEGER          NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    event_id          INTEGER          NOT NULL REFERENCES events(id) ON DELETE CASCADE,
    score_value       DOUBLE PRECISION NOT NULL,
    score_time        DOUBLE PRECISION NOT NULL,
    bought            BOOLEAN          NOT NULL DEFAULT FALSE,
    bought_time       DOUBLE PRECISION,
    view_window_start DOUBLE PRECISION,
    view_window_best  DOUBLE PRECISION,
    PRIMARY KEY (user_id, event_id)
);

CREATE TABLE IF NOT EXISTS user_score_states (
    user_id         INTEGER     PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    last_batch_name VARCHAR(64) NOT NULL DEFAULT '',
    sessions        JSONB       NOT NULL DEFAULT '{}'
);

CREATE INDEX IF NOT EXISTS idx_user_event_scores_event ON user_event_scores (event_id);
"""


def make_user_event_score(row_data: dict) -> UserEventScore:
    # Đóng gói 1 dòng của bảng user_event_scores thành 1 UserEventScore.
    # Cột nào NULL thì không đưa vào (giống lúc chưa có trường đó)
    event_score: UserEventScore = UserEventScore(
        event_id=row_data["event_id"],
        value=row_data["score_value"],
        time=row_data["score_time"],
        bought=row_data["bought"],
    )
    if row_data["bought_time"] is not None:
        event_score["bought_time"] = row_data["bought_time"]
    if row_data["view_window_start"] is not None:
        event_score["view_window_start"] = row_data["view_window_start"]
        event_score["view_window_best"] = row_data["view_window_best"]
    return event_score


def get_user_event_scores(user_id: int) -> list[UserEventScore]:
    # Điểm yêu thích của 1 user với từng sự kiện (API gợi ý dùng).
    # Trả về: list UserEventScore (điểm đúng như đã lưu, chưa giảm theo ngày)
    score_sql: str = """
        SELECT user_id, event_id, score_value, score_time, bought,
               bought_time, view_window_start, view_window_best
        FROM user_event_scores
        WHERE user_id = %s
    """
    score_list: list[UserEventScore] = []
    row_data: dict
    for row_data in run_query(score_sql, (user_id,)):
        event_score: UserEventScore = make_user_event_score(row_data)
        score_list.append(event_score)
    return score_list


def create_score_tables() -> None:
    # Tạo 2 bảng điểm nếu chưa có (worker gọi 1 lần lúc bật)
    # Nhận: không nhận gì
    # Trả về: không trả gì
    run_update(CREATE_SCORE_TABLE_SQL, None)


def read_user_score_data_list(user_id_list: list[int]) -> dict[int, UserScoreState]:
    # Đọc điểm của nhiều user cùng lúc (2 câu SELECT cho cả danh sách, không đọc từng user)
    # Nhận: danh sách user_id
    # Trả về: dict user_id -> UserScoreState (user chưa có điểm thì trả về dữ liệu rỗng)

    # --- Bước 1: user nào cũng có sẵn dữ liệu rỗng ---
    user_data_by_id: dict[int, UserScoreState] = {}
    user_id: int
    for user_id in user_id_list:
        user_data_by_id[user_id] = UserScoreState(
            user_id=user_id, last_batch_name="", scores={}, sessions={}
        )

    # --- Bước 2: đọc lô cuối đã tính và các phiên gợi ý đang mở (bảng user_score_states) ---
    state_sql: str = """
        SELECT user_id, last_batch_name, sessions
        FROM user_score_states
        WHERE user_id = ANY(%s)
    """
    row_data: dict
    for row_data in run_query(state_sql, (user_id_list,)):
        user_data: UserScoreState = user_data_by_id[row_data["user_id"]]
        user_data["last_batch_name"] = row_data["last_batch_name"]
        # Cột JSONB được psycopg2 tự đổi thành dict
        user_data["sessions"] = row_data["sessions"]

    # --- Bước 3: đọc điểm từng sự kiện (bảng user_event_scores), mỗi dòng đóng gói thành
    #     1 UserEventScore. Cột nào NULL thì không đưa vào (giống lúc chưa có trường đó) ---
    score_sql: str = """
        SELECT user_id, event_id, score_value, score_time, bought,
               bought_time, view_window_start, view_window_best
        FROM user_event_scores
        WHERE user_id = ANY(%s)
    """
    for row_data in run_query(score_sql, (user_id_list,)):
        event_score: UserEventScore = make_user_event_score(row_data)
        user_data_by_id[row_data["user_id"]]["scores"][str(row_data["event_id"])] = event_score

    return user_data_by_id


def make_score_row_dict(user_data: UserScoreState) -> dict[str, tuple]:
    # Đổi điểm của 1 user trên RAM thành các dòng của bảng user_event_scores
    # (service so 2 lần chụp này để biết dòng nào đã đổi, chỉ ghi dòng đã đổi)
    # Nhận: UserScoreState
    # Trả về: dict event_id (chuỗi) -> 1 dòng (tuple đúng thứ tự cột của bảng)
    user_id: int = user_data["user_id"]
    row_dict: dict[str, tuple] = {}
    event_key: str
    for event_key in user_data["scores"]:
        event_score: UserEventScore = user_data["scores"][event_key]
        # dict.get: trường nào không có thì lấy None (lưu NULL)
        row_dict[event_key] = (
            user_id,
            int(event_key),
            event_score["value"],
            event_score["time"],
            event_score.get("bought", False),
            event_score.get("bought_time"),
            event_score.get("view_window_start"),
            event_score.get("view_window_best"),
        )
    return row_dict


def save_score_changes(
    changed_row_list: list[tuple],
    deleted_key_list: list[tuple],
    user_data_list: list[UserScoreState],
) -> None:
    # Ghi các thay đổi điểm trong 1 giao dịch:
    #   thêm / sửa dòng điểm đã đổi -> xóa dòng điểm đã bị dọn -> cập nhật lô cuối đã tính.
    # Lỗi giữa chừng thì không lưu gì cả (DB tự hủy giao dịch), file lô vẫn nằm trong pending,
    # worker tính lại sau, nên không mất log và không cộng điểm 2 lần.
    # Nhận: các dòng điểm mới hoặc đã đổi, các cặp (user_id, event_id) cần xóa,
    #       điểm các user vừa đổi (để lưu lô cuối đã tính và các phiên đang mở)
    # Trả về: không trả gì
    upsert_score_sql: str = """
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
    delete_score_sql: str = """
        DELETE FROM user_event_scores AS score
        USING (VALUES %s) AS removed (user_id, event_id)
        WHERE score.user_id = removed.user_id AND score.event_id = removed.event_id
    """
    save_state_sql: str = """
        INSERT INTO user_score_states (user_id, last_batch_name, sessions)
        VALUES %s
        ON CONFLICT (user_id) DO UPDATE
        SET last_batch_name = EXCLUDED.last_batch_name, sessions = EXCLUDED.sessions
    """

    # 1 dòng user_score_states cho mỗi user: (user_id, lô cuối đã tính, các phiên dạng chuỗi JSON)
    state_row_list: list[tuple] = []
    user_data: UserScoreState
    for user_data in user_data_list:
        # hàm thư viện json: đổi dict phiên gợi ý thành chuỗi JSON
        state_row_list.append(
            (user_data["user_id"], user_data["last_batch_name"], json.dumps(user_data["sessions"]))
        )

    # Cần nhiều câu SQL trong cùng 1 giao dịch nên tự mở kết nối, không dùng run_update
    # hàm thư viện psycopg2: mở kết nối tới DB
    db_connection: psycopg2.extensions.connection = psycopg2.connect(**DB_CONFIG)
    try:
        db_cursor: psycopg2.extensions.cursor
        with db_connection.cursor() as db_cursor:
            # hàm thư viện psycopg2: gom nhiều dòng vào 1 câu SQL, mỗi câu tối đa page_size dòng
            if len(changed_row_list) > 0:
                execute_values(
                    db_cursor, upsert_score_sql, changed_row_list, page_size=SCORE_INSERT_PAGE_SIZE
                )
            if len(deleted_key_list) > 0:
                execute_values(
                    db_cursor, delete_score_sql, deleted_key_list, page_size=SCORE_INSERT_PAGE_SIZE
                )
            if len(state_row_list) > 0:
                execute_values(
                    db_cursor, save_state_sql, state_row_list, page_size=SCORE_INSERT_PAGE_SIZE
                )
        # hàm thư viện psycopg2: lưu thay đổi (cả 3 câu SQL cùng được lưu)
        db_connection.commit()
    finally:
        # hàm thư viện psycopg2: đóng kết nối (chưa commit thì mọi thay đổi bị hủy)
        db_connection.close()
