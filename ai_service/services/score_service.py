# Cách tính điểm user thích 1 sự kiện (giải thích: docs/CONG_THUC_DIEM_YEU_THICH.md)
#
#   Xem sự kiện       : + VIEW_SCORE + điểm thưởng theo số giây xem
#   (xem dưới MISCLICK_SECONDS giây chỉ được MISCLICK_SCORE).
#                       Xem lại cùng sự kiện trong VIEW_REPEAT_MINUTES phút:
#                       chỉ tính lần xem có điểm cao nhất (chống F5)
#   Bắt đầu đặt vé    : + CHECKOUT_SCORE
#   Mua vé thành công : + BUY_SCORE, đánh dấu "bought" = True và lưu ngày mua "bought_time"
#   Bấm từ tìm kiếm   : xem từ MISCLICK_SECONDS giây trở lên -> + SEARCH_CLICK_SCORE (ngoài điểm xem),
#                       mỗi sự kiện 1 lần trong lúc phiên tìm kiếm còn mở
#   Đóng phiên gợi ý  : không bấm card nào -> không đổi điểm (user chỉ lướt qua).
#                       Có bấm -> D = trang sâu nhất có card được bấm, card bị lướt qua ở trang k
#                       (k <= D) trừ SKIP_MINUS_SCORE * (D - k + 1): phải bấm "Xem thêm" càng
#                       nhiều lần thì card ở trên càng bị trừ nặng.
#                       Tổng điểm bị trừ chia đều cộng cho các card được bấm:
#                       trừ bao nhiêu cộng bấy nhiêu, tổng điểm của phiên không đổi.
#                       Phiên tìm kiếm khi đóng không trừ điểm ai
#   Giảm theo ngày    : điểm bây giờ = điểm cũ * 0.5 ^ (số ngày đã qua / DAYS_TO_HALF_SCORE)
#
# Mỗi sự kiện lưu: value (điểm), time (lúc lưu điểm đó),
# và vài thông tin phụ (đã mua chưa, lần xem gần nhất).
# Khi có điểm mới: value = điểm cũ (đã giảm tới bây giờ) + điểm mới, time = bây giờ.
#
# Cấu trúc dữ liệu:
#   log đầu vào      : schemas/log_schema.py   (ActionLog, ShowLog)
#   điểm 1 user      : schemas/score_schema.py (UserScoreData, ScoreItem, SessionData)
#   lưu điểm vào DB  : repositories/score_repository.py

# từ file: schemas/log_schema.py - cấu trúc 1 log (hành động, phiên gợi ý)
from schemas.log_schema import ActionLog, ShowLog

# từ file: schemas/score_schema.py - cấu trúc điểm của user
from schemas.score_schema import UserScoreData, ScoreItem, SessionData, ViewScoreResult

# từ file: repositories/score_repository.py - tạo bảng, đọc / ghi điểm của nhiều user
from repositories.score_repository import (
    create_score_tables,
    read_user_score_data_list,
    make_score_row_dict,
    make_state_row,
    save_score_changes,
)

# từ file: config.py - các con số để tính điểm
from config import (
    VIEW_SCORE,
    VIEW_TIME_SCORE_MAX,
    VIEW_TIME_MAX_SECONDS,
    MISCLICK_SECONDS,
    MISCLICK_SCORE,
    VIEW_REPEAT_MINUTES,
    CHECKOUT_SCORE,
    BUY_SCORE,
    BUY_MEMORY_DAYS,
    DAYS_TO_HALF_SCORE,
    SESSION_CLOSE_MINUTES,
    SKIP_MINUS_SCORE,
    SEARCH_CLICK_SCORE,
    FEED_CLOSE_GRACE_SECONDS,
)

# ====== Hằng số chỉ dùng trong file này ======
# Điểm (sau khi đã giảm theo ngày) gần bằng 0 hơn mức này thì xóa khỏi file cho gọn
SCORE_REMOVE_BELOW = 0.05

SECONDS_PER_DAY = 86400


def reduce_score_by_time(score: float, from_time: float, to_time: float) -> float:
    # Điểm giảm dần theo ngày: cứ DAYS_TO_HALF_SCORE ngày thì còn một nửa
    # Nhận: điểm đã lưu lúc from_time, thời điểm cần tính to_time
    # Trả về: điểm còn lại tại to_time
    if to_time <= from_time:
        return score

    passed_days = (to_time - from_time) / SECONDS_PER_DAY
    keep_part = 0.5 ** (passed_days / DAYS_TO_HALF_SCORE)
    return score * keep_part


def add_score(user_data: UserScoreData, event_id: int, score: float, now_time: float) -> ScoreItem:
    # Cộng điểm cho 1 sự kiện của user (score âm thì là trừ điểm)
    # Nhận: điểm của user, sự kiện, số điểm cần cộng, thời điểm cộng
    # Trả về: ô điểm của sự kiện sau khi cộng (để hàm gọi ghi thêm thông tin phụ)
    # Khóa trong JSON luôn là chuỗi nên đổi event_id sang chuỗi
    event_key = str(event_id)
    score_dict = user_data["scores"]

    if event_key in score_dict:
        old_item = score_dict[event_key]
        old_score = reduce_score_by_time(old_item["value"], old_item["time"], now_time)
        # Chép lại các thông tin phụ của lần trước (đã mua chưa, ngày mua, lần xem gần nhất)
        new_item = dict(old_item)
    else:
        old_score = 0.0
        new_item = ScoreItem(bought=False)

    new_item["value"] = old_score + score
    new_item["time"] = now_time
    score_dict[event_key] = new_item
    return new_item


def get_view_score_to_add(
    user_data: UserScoreData, event_id: int, view_seconds: int, now_time: float
) -> ViewScoreResult:
    # Chống F5: xem lại cùng 1 sự kiện trong VIEW_REPEAT_MINUTES
    # phút thì chỉ tính lần xem có điểm cao nhất.
    # Ví dụ: lần 1 xem 5 giây (1.08 điểm), lần 2 xem 120 giây
    # (3 điểm) -> lần 2 chỉ cộng thêm 3 - 1.08 = 1.92.
    # Lần 3, 4, 5... không xem lâu hơn thì không cộng gì.
    # Nhận: điểm của user, sự kiện, số giây xem, thời điểm xem
    # Trả về: ViewScoreResult (schemas/score_schema.py) gồm
    #   score_to_add (điểm cần cộng), window_start, window_best (cửa sổ xem mới)
    view_score = get_view_score(view_seconds)
    event_key = str(event_id)

    # Kết quả khi tính như lần xem đầu tiên: cộng đủ điểm, mở cửa sổ xem mới từ bây giờ
    new_window_result = ViewScoreResult(
        score_to_add=view_score, window_start=now_time, window_best=view_score
    )

    # --- Trường hợp 1: chưa xem bao giờ,
    # hoặc lần xem gần nhất đã quá VIEW_REPEAT_MINUTES phút -> tính như lần đầu ---
    if event_key not in user_data["scores"]:
        return new_window_result
    score_item = user_data["scores"][event_key]
    if "view_window_start" not in score_item:
        return new_window_result
    if now_time - score_item["view_window_start"] >= VIEW_REPEAT_MINUTES * 60:
        return new_window_result

    # --- Trường hợp 2: còn trong khoảng VIEW_REPEAT_MINUTES phút
    # -> chỉ cộng phần điểm cao hơn lần tốt nhất trước đó, giữ nguyên lúc bắt đầu cửa sổ ---
    best_score = score_item["view_window_best"]
    if view_score <= best_score:
        # Xem không lâu hơn lần tốt nhất: không cộng gì
        return ViewScoreResult(
            score_to_add=0.0, window_start=score_item["view_window_start"], window_best=best_score
        )

    # Xem lâu hơn lần tốt nhất: chỉ cộng phần chênh, lần này thành lần tốt nhất
    return ViewScoreResult(
        score_to_add=view_score - best_score,
        window_start=score_item["view_window_start"],
        window_best=view_score,
    )


def get_view_score(view_seconds: int) -> float:
    # Điểm cho 1 lần xem trang chi tiết sự kiện: xem càng lâu càng nhiều điểm, nhưng có mức tối đa
    # Nhận: số giây user ở lại trang chi tiết
    # Trả về: MISCLICK_SCORE nếu bấm nhầm,
    #         còn lại từ VIEW_SCORE tới VIEW_SCORE + VIEW_TIME_SCORE_MAX
    if view_seconds < MISCLICK_SECONDS:
        return MISCLICK_SCORE

    used_seconds = view_seconds
    if used_seconds > VIEW_TIME_MAX_SECONDS:
        used_seconds = VIEW_TIME_MAX_SECONDS

    return VIEW_SCORE + VIEW_TIME_SCORE_MAX * used_seconds / VIEW_TIME_MAX_SECONDS


def get_action_score(log_data: ActionLog) -> float:
    # Điểm cộng cho 1 hành động của user:
    # VIEW tính theo số giây xem, CHECKOUT và BUY là điểm cố định
    # Nhận: 1 log hành động
    # Trả về: số điểm cần cộng (hành động lạ thì 0)
    action = log_data["action"]
    if action == "VIEW":
        return get_view_score(log_data["view_seconds"])
    if action == "CHECKOUT":
        return CHECKOUT_SCORE
    if action == "BUY":
        return BUY_SCORE
    return 0.0


def get_session_kind(session_data: SessionData) -> str:
    # Phiên cũ (trước khi có "kind") đều là phiên gợi ý
    return session_data.get("kind", "RECOMMEND")


def get_card_page_list(session_data: SessionData) -> list[int]:
    # Trang của từng card (cùng thứ tự với "shown"). Phiên cũ chưa có "pages": coi như 1 trang
    if "pages" in session_data and len(session_data["pages"]) == len(session_data["shown"]):
        return session_data["pages"]
    return [0] * len(session_data["shown"])


def get_session_score_changes(session_data: SessionData) -> dict[int, float]:
    # Điểm thay đổi của từng sự kiện khi đóng 1 phiên gợi ý.
    # Luật: trừ điểm card này thì phải cộng cho card khác, không trừ suông:
    #   - Phiên tìm kiếm, hoặc không bấm card nào: không đổi điểm. User chỉ lướt qua trang,
    #     không có gì cho biết user chê các card này.
    #   - Có bấm: gọi D = trang sâu nhất có card được bấm (trang đầu là 0).
    #     Card bị lướt qua ở trang k <= D bị trừ SKIP_MINUS_SCORE * (D - k + 1):
    #     user phải bấm "Xem thêm" (D - k) lần sau trang đó mới tìm được cái muốn xem.
    #     Card ở trang sau D không bị trừ (tải thêm nhưng không bấm gì = chỉ lướt qua).
    #     Tổng phần bị trừ chia đều cộng cho các card được bấm. Tổng thay đổi của phiên luôn = 0
    #     nên điểm không bị kéo âm dần theo số lần tải trang.
    # Nhận: 1 phiên. Trả về: {event_id: điểm thay đổi}, phiên không bấm gì thì rỗng
    if get_session_kind(session_data) == "SEARCH":
        return {}
    shown_list = session_data["shown"]
    page_list = get_card_page_list(session_data)
    clicked_list = []
    deepest_page = 0
    for index in range(len(shown_list)):
        event_id = shown_list[index]
        if event_id in session_data["clicked"] and event_id not in clicked_list:
            clicked_list.append(event_id)
            deepest_page = max(deepest_page, page_list[index])
    if len(clicked_list) == 0:
        return {}

    change_by_id = {}
    total_minus = 0.0
    for index in range(len(shown_list)):
        event_id = shown_list[index]
        page = page_list[index]
        if event_id in clicked_list or event_id in change_by_id or page > deepest_page:
            continue
        # bấm ở trang 3 (D = 2): card trang 1 -0.06, trang 2 -0.04, trang 3 -0.02
        minus_score = SKIP_MINUS_SCORE * (deepest_page - page + 1)
        change_by_id[event_id] = -minus_score
        total_minus = total_minus + minus_score

    for event_id in clicked_list:
        change_by_id[event_id] = total_minus / len(clicked_list)
    return change_by_id


def add_session_page(user_data: UserScoreData, log_data: ShowLog) -> None:
    # Log SHOW: mở phiên mới, hoặc thêm 1 trang vào phiên đang mở (bấm "Xem thêm" dùng lại mã phiên).
    # Phiên tính giờ đóng từ lần tải trang cuối.
    # Log cũ (trước khi có "kind", "page") coi là phiên gợi ý 1 trang
    kind = log_data.get("kind", "RECOMMEND")
    page = log_data.get("page", 0)
    session_id = log_data["session_id"]
    session_dict = user_data["sessions"]
    if session_id not in session_dict:
        session_dict[session_id] = SessionData(
            time=log_data["time"], shown=[], clicked=[], pages=[], kind=kind
        )
    session_data = session_dict[session_id]
    page_list = list(get_card_page_list(session_data))
    for event_id in log_data["shown_event_ids"]:
        if event_id not in session_data["shown"]:
            session_data["shown"].append(event_id)
            page_list.append(page)
    session_data["pages"] = page_list
    session_data["time"] = log_data["time"]
    if kind == "FEED" and page == 0:
        mark_old_feed_sessions_to_close(user_data, session_id, log_data["time"])


def get_session_close_time(session_data: SessionData) -> float:
    # Lúc đóng phiên: SESSION_CLOSE_MINUTES phút sau lần tải part cuối,
    # hoặc sớm hơn nếu user đã mở phiên FEED mới (close_at)
    close_time = session_data["time"] + SESSION_CLOSE_MINUTES * 60
    if "close_at" in session_data:
        close_time = min(close_time, session_data["close_at"])
    return close_time


def mark_old_feed_sessions_to_close(user_data: UserScoreData, new_session_id: str, now_time: float):
    # User mở phiên FEED mới (part 0): các phiên FEED cũ coi như xong, đóng sau
    # FEED_CLOSE_GRACE_SECONDS giây (chờ log VIEW của sự kiện vừa xem tới kịp)
    for session_id, session_data in user_data["sessions"].items():
        if session_id == new_session_id or get_session_kind(session_data) != "FEED":
            continue
        if "close_at" not in session_data:
            session_data["close_at"] = now_time + FEED_CLOSE_GRACE_SECONDS


def get_search_bonus(user_data: UserScoreData, log_data: ActionLog) -> float:
    # Điểm thưởng khi user bấm vào sự kiện từ kết quả tìm kiếm (log VIEW mang mã phiên tìm kiếm).
    # Chỉ thưởng khi: sự kiện có trong kết quả của phiên đó, xem từ MISCLICK_SECONDS giây,
    # và chưa được thưởng ở phiên tìm kiếm nào còn mở (tìm lại rồi bấm lại không cộng thêm).
    # Ghi nhớ đã thưởng vào danh sách "bonus" của phiên.
    session_dict = user_data["sessions"]
    session_id = log_data["session_id"]
    event_id = log_data["event_id"]
    if session_id not in session_dict:
        return 0.0
    session_data = session_dict[session_id]
    if get_session_kind(session_data) != "SEARCH" or event_id not in session_data["shown"]:
        return 0.0
    if log_data["view_seconds"] < MISCLICK_SECONDS:
        return 0.0
    for other_session in session_dict.values():
        if event_id in other_session.get("bonus", []):
            return 0.0
    session_data["bonus"] = session_data.get("bonus", []) + [event_id]
    return SEARCH_CLICK_SCORE


def close_old_sessions(user_data: UserScoreData, now_time: float) -> None:
    # Đóng các phiên gợi ý đã quá SESSION_CLOSE_MINUTES phút, đổi điểm theo
    # get_session_score_changes (trừ card bị lướt qua, cộng đúng bấy nhiêu cho card được bấm).
    # Nhận: điểm của user, thời điểm hiện tại
    # Trả về: không trả gì, sửa thẳng vào user_data (đổi điểm, xóa phiên đã đóng)
    session_dict = user_data["sessions"]

    # --- Giai đoạn 1: lọc ra các phiên đã tới lúc đóng: quá giờ, hoặc phiên FEED cũ
    # mà user đã mở phiên FEED mới (F5, bấm sự kiện rồi quay lại) ---
    old_session_id_list = []
    for session_id in session_dict:
        session_data = session_dict[session_id]
        if now_time >= get_session_close_time(session_data):
            old_session_id_list.append(session_id)

    # --- Giai đoạn 2: đổi điểm tại đúng lúc đóng phiên rồi xóa phiên ---
    for session_id in old_session_id_list:
        session_data = session_dict[session_id]
        close_time = get_session_close_time(session_data)
        change_by_id = get_session_score_changes(session_data)
        for event_id in change_by_id:
            add_score(user_data, event_id, change_by_id[event_id], close_time)
        del session_dict[session_id]


def update_user_with_logs(user_data: UserScoreData, log_list: list[ActionLog | ShowLog]) -> None:
    # Xử lý lần lượt các log của 1 user (log đã xếp theo thứ tự thời gian)
    # Nhận: điểm của user, các log mới của user đó
    # Trả về: không trả gì, sửa thẳng vào user_data (cộng/trừ điểm, mở/đóng phiên)

    for log_data in log_list:
        log_time = log_data["time"]

        # --- Bước 1: đóng các phiên cũ đã quá giờ trước khi xử lý log này ---
        close_old_sessions(user_data, log_time)

        # --- Bước 2: log SHOW = API gợi ý / tìm kiếm vừa cho user xem 1 trang sự kiện
        # -> mở phiên hoặc thêm trang vào phiên ---
        if log_data["action"] == "SHOW":
            add_session_page(user_data, log_data)

        # --- Bước 3: VIEW = user xem sự kiện ---
        # Cộng điểm (có chống F5), nhớ khoảng xem hiện tại
        elif log_data["action"] == "VIEW":
            view_result = get_view_score_to_add(
                user_data, log_data["event_id"], log_data["view_seconds"], log_time
            )
            # Bấm từ kết quả tìm kiếm: cộng thêm điểm thưởng (chỉ thua mua vé)
            search_bonus = get_search_bonus(user_data, log_data)
            score_item = add_score(
                user_data,
                log_data["event_id"],
                view_result["score_to_add"] + search_bonus,
                log_time,
            )
            score_item["view_window_start"] = view_result["window_start"]
            score_item["view_window_best"] = view_result["window_best"]

        # --- Bước 4: CHECKOUT / BUY -> cộng điểm cố định ---
        # BUY thì nhớ thêm là đã mua và ngày mua
        else:
            score_item = add_score(
                user_data, log_data["event_id"], get_action_score(log_data), log_time
            )
            if log_data["action"] == "BUY":
                score_item["bought"] = True
                score_item["bought_time"] = log_time

        # --- Bước 5: nếu hành động đến từ 1 phiên gợi ý thì đánh dấu sự kiện đó đã được bấm
        # (không bị trừ điểm) ---
        if log_data["action"] != "SHOW":
            session_id = log_data["session_id"]
            if session_id in user_data["sessions"]:
                session_data = user_data["sessions"][session_id]
                if log_data["event_id"] not in session_data["clicked"]:
                    session_data["clicked"].append(log_data["event_id"])


def remove_small_scores(user_data: UserScoreData, now_time: float) -> None:
    # Xóa các sự kiện có điểm (đã giảm theo ngày) gần bằng 0 để bảng điểm luôn gọn.
    # Không xóa sự kiện mới mua trong BUY_MEMORY_DAYS ngày
    # (vẫn cần nhớ để làm gốc gợi ý "liên quan").
    # Nhận: điểm của user, thời điểm hiện tại
    # Trả về: không trả gì, xóa thẳng trong user_data
    score_dict = user_data["scores"]

    # --- Giai đoạn 1: lọc ra các sự kiện có điểm quá nhỏ và không phải mới mua ---
    small_event_key_list = []
    for event_key in score_dict:
        score_item = score_dict[event_key]
        score_now = reduce_score_by_time(score_item["value"], score_item["time"], now_time)
        if abs(score_now) < SCORE_REMOVE_BELOW:
            if is_recently_bought(score_item, now_time) == False:
                small_event_key_list.append(event_key)

    # --- Giai đoạn 2: xóa ---
    for event_key in small_event_key_list:
        del score_dict[event_key]


def is_recently_bought(score_item: ScoreItem, now_time: float) -> bool:
    # Sự kiện có được mua trong BUY_MEMORY_DAYS ngày gần đây không
    # (chưa mua thì không có khóa "bought_time")
    # Nhận: ô điểm của 1 sự kiện, thời điểm hiện tại
    # Trả về: True nếu mới mua, False nếu chưa mua hoặc mua đã lâu
    if "bought_time" not in score_item:
        return False
    return now_time - score_item["bought_time"] < BUY_MEMORY_DAYS * SECONDS_PER_DAY


def prepare_score_tables() -> None:
    # Tạo bảng điểm trong DB nếu chưa có (worker gọi 1 lần lúc bật)
    # Nhận: không nhận gì
    # Trả về: không trả gì
    create_score_tables()


def read_many_user_scores(user_id_list: list[int]) -> dict[int, UserScoreData]:
    # Đọc điểm của nhiều user cùng lúc (worker dùng khi tính 1 lô log)
    # Nhận: danh sách user_id
    # Trả về: dict user_id -> UserScoreData (user chưa có điểm thì dữ liệu rỗng)
    return read_user_score_data_list(user_id_list)


def make_saved_rows(user_data: UserScoreData) -> dict[str, tuple]:
    # Chụp lại các dòng điểm của user đúng như đang có trong DB
    # (worker gọi ngay sau khi đọc điểm từ DB, để lần ghi sau biết dòng nào đã đổi)
    # Nhận: UserScoreData
    # Trả về: dict event_id (chuỗi) -> 1 dòng điểm
    return make_score_row_dict(user_data)


def save_many_user_scores(
    user_data_list: list[UserScoreData], saved_row_by_user: dict[int, dict], now_time: float
) -> int:
    # Dọn điểm quá nhỏ rồi ghi điểm của nhiều user vào DB trong 1 giao dịch.
    # Chỉ ghi dòng điểm đã thay đổi so với lần ghi trước (saved_row_by_user),
    # vì trong 3 giây mỗi user thường chỉ đổi điểm vài sự kiện.
    # Nhận: điểm các user vừa đổi, các dòng đã có trong DB của từng user, thời điểm hiện tại
    # Trả về: số dòng điểm đã ghi (thêm / sửa / xóa). saved_row_by_user được cập nhật sau khi ghi

    # --- Bước 1: so với lần ghi trước, lọc ra dòng mới / đã đổi / đã bị dọn ---
    changed_row_list = []
    deleted_key_list = []
    state_row_list = []
    new_row_dict_by_user = {}
    for user_data in user_data_list:
        user_id = user_data["user_id"]
        remove_small_scores(user_data, now_time)
        new_row_dict = make_score_row_dict(user_data)
        # dict.get: user chưa từng ghi thì coi như chưa có dòng nào
        old_row_dict = saved_row_by_user.get(user_id, {})

        for event_key in new_row_dict:
            if old_row_dict.get(event_key) != new_row_dict[event_key]:
                changed_row_list.append(new_row_dict[event_key])
        for event_key in old_row_dict:
            if event_key not in new_row_dict:
                deleted_key_list.append((user_id, int(event_key)))

        state_row_list.append(make_state_row(user_data))
        new_row_dict_by_user[user_id] = new_row_dict

    # --- Bước 2: ghi vào DB (lỗi thì báo ra ngoài, saved_row_by_user giữ nguyên) ---
    save_score_changes(changed_row_list, deleted_key_list, state_row_list)

    # --- Bước 3: ghi xong mới nhớ lại các dòng hiện có trong DB ---
    for user_id in new_row_dict_by_user:
        saved_row_by_user[user_id] = new_row_dict_by_user[user_id]
    return len(changed_row_list) + len(deleted_key_list)


def get_user_score_list(user_id: int, now_time: float) -> list[list]:
    # Lấy danh sách điểm của user để API gợi ý dùng
    # Nhận: user_id, thời điểm hiện tại
    # Trả về: danh sách điểm, điểm cao đứng trước. Mỗi dòng:
    #   [điểm bây giờ, event_id, đã mua hay chưa, mới mua trong BUY_MEMORY_DAYS ngày hay không]
    user_data = read_many_user_scores([user_id])[user_id]
    score_dict = user_data["scores"]

    score_list = []
    for event_key in score_dict:
        score_item = score_dict[event_key]
        score_now = reduce_score_by_time(score_item["value"], score_item["time"], now_time)

        bought = False
        if "bought" in score_item:
            bought = score_item["bought"]

        score_list.append(
            [score_now, int(event_key), bought, is_recently_bought(score_item, now_time)]
        )

    # Sắp xếp giảm dần theo điểm (số đầu tiên của mỗi cặp là điểm)
    score_list.sort(reverse=True)
    return score_list
