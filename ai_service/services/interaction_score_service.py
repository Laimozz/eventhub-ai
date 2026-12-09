# Nghiệp vụ điểm yêu thích của user với từng sự kiện (giải thích: docs/CONG_THUC_DIEM_YEU_THICH.md)
#
#   Xem sự kiện       : + VIEW_SCORE + điểm thưởng theo số giây xem
#                       (xem dưới MISCLICK_SECONDS giây chỉ được MISCLICK_SCORE).
#                       Xem lại cùng sự kiện trong VIEW_REPEAT_MINUTES phút:
#                       chỉ tính lần xem có điểm cao nhất (chống F5)
#   Bắt đầu đặt vé    : + CHECKOUT_SCORE
#   Mua vé thành công : + BUY_SCORE, đánh dấu "bought" = True và lưu ngày mua "bought_time"
#   Bấm từ tìm kiếm   : xem từ MISCLICK_SECONDS giây trở lên -> + SEARCH_CLICK_SCORE (ngoài điểm xem),
#                       mỗi sự kiện 1 lần trong lúc phiên tìm kiếm còn mở
#   Đóng phiên gợi ý  : không bấm card nào -> không đổi điểm (user chỉ lướt qua).
#                       Có bấm -> card bị lướt qua bị trừ, card được bấm được cộng đúng bấy nhiêu
#                       (xem get_session_score_changes)
#   Giảm theo ngày    : điểm bây giờ = điểm cũ * 0.5 ^ (số ngày đã qua / DAYS_TO_HALF_SCORE)
#
# Ai gọi hàm nào:
#   worker (workers/interaction_score_worker.py)                : read_many_user_scores -> update_user_with_logs
#                                               -> save_many_user_scores
#
# Cấu trúc dữ liệu:
#   log đầu vào      : dto/interaction_log_dto.py   (ActionLog, ShowLog)
#   điểm 1 user      : models/user_score_model.py (UserScoreState, UserEventScore, RecommendationSession)
#   đọc / ghi DB     : repositories/interaction_score_repository.py

# thư viện chuẩn Python: typing - cast báo cho trình kiểm tra kiểu biết kiểu thật của biến
from typing import cast

# từ file: dto/interaction_log_dto.py - cấu trúc 1 log (hành động, phiên gợi ý)
from dto.interaction_log_dto import ActionLog, ShowLog

# từ file: models/user_score_model.py - cấu trúc điểm của user
from models.user_score_model import UserScoreState, UserEventScore, RecommendationSession

# từ file: repositories/interaction_score_repository.py - tạo bảng, đọc / ghi điểm của nhiều user
from repositories.interaction_score_repository import (
    read_user_score_data_list,
    make_score_row_dict,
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
# Điểm (sau khi đã giảm theo ngày) gần bằng 0 hơn mức này thì xóa khỏi DB cho gọn
SCORE_REMOVE_BELOW = 0.05

SECONDS_PER_DAY = 86400


# ================= CÔNG THỨC ĐIỂM (chỉ tính toán, không đọc / ghi DB) =================


def reduce_score_by_time(score_value: float, from_time: float, to_time: float) -> float:
    # Điểm giảm dần theo ngày: cứ DAYS_TO_HALF_SCORE ngày thì còn một nửa
    # Nhận: điểm đã lưu lúc from_time, thời điểm cần tính to_time
    # Trả về: điểm còn lại tại to_time
    if to_time <= from_time:
        return score_value
    passed_days: float = (to_time - from_time) / SECONDS_PER_DAY
    return score_value * 0.5 ** (passed_days / DAYS_TO_HALF_SCORE)


def get_view_score(view_seconds: int) -> float:
    # Điểm cho 1 lần xem trang chi tiết sự kiện: xem càng lâu càng nhiều điểm, có mức tối đa
    # Nhận: số giây user ở lại trang chi tiết
    # Trả về: MISCLICK_SCORE nếu bấm nhầm, còn lại từ VIEW_SCORE tới VIEW_SCORE + VIEW_TIME_SCORE_MAX
    if view_seconds < MISCLICK_SECONDS:
        return MISCLICK_SCORE
    used_seconds: int = min(view_seconds, VIEW_TIME_MAX_SECONDS)
    return VIEW_SCORE + VIEW_TIME_SCORE_MAX * used_seconds / VIEW_TIME_MAX_SECONDS


def get_session_score_changes(session_data: RecommendationSession) -> dict[int, float]:
    # Điểm thay đổi của từng sự kiện khi đóng 1 phiên gợi ý.
    # Luật: trừ điểm card này thì phải cộng cho card khác, không trừ suông:
    #   - Phiên tìm kiếm, hoặc không bấm card nào: không đổi điểm (user chỉ lướt qua).
    #   - Có bấm: gọi D = trang sâu nhất có card được bấm (trang đầu là 0).
    #     Card bị lướt qua ở trang k <= D bị trừ SKIP_MINUS_SCORE * (D - k + 1):
    #     user phải bấm "Xem thêm" (D - k) lần sau trang đó mới tìm được cái muốn xem.
    #     Card ở trang sau D không bị trừ. Tổng phần bị trừ chia đều cộng cho các card được bấm,
    #     nên tổng thay đổi của phiên luôn = 0.
    # Nhận: 1 phiên. Trả về: {event_id: điểm thay đổi}, phiên không bấm gì thì rỗng
    # Phiên cũ lưu trước khi có "kind" là phiên gợi ý, trước khi có "pages" thì coi như 1 trang
    if session_data.get("kind", "RECOMMEND") == "SEARCH":
        return {}
    shown_list: list[int] = session_data["shown"]
    page_list: list[int] = session_data.get("pages", [])
    if len(page_list) != len(shown_list):
        page_list = [0] * len(shown_list)

    # --- Bước 1: các card được bấm và trang sâu nhất có card được bấm ---
    clicked_list: list[int] = []
    deepest_page: int = 0
    card_position: int
    for card_position in range(len(shown_list)):
        event_id: int = shown_list[card_position]
        if event_id in session_data["clicked"] and event_id not in clicked_list:
            clicked_list.append(event_id)
            deepest_page = max(deepest_page, page_list[card_position])
    if len(clicked_list) == 0:
        return {}

    # --- Bước 2: trừ card bị lướt qua (bấm ở trang 3, D = 2: trang 1 -0.06, 2 -0.04, 3 -0.02) ---
    change_by_id: dict[int, float] = {}
    total_minus_score: float = 0.0
    for card_position in range(len(shown_list)):
        event_id = shown_list[card_position]
        page_number: int = page_list[card_position]
        if event_id in clicked_list or event_id in change_by_id or page_number > deepest_page:
            continue
        minus_score: float = SKIP_MINUS_SCORE * (deepest_page - page_number + 1)
        change_by_id[event_id] = -minus_score
        total_minus_score = total_minus_score + minus_score

    # --- Bước 3: chia đều phần bị trừ cho các card được bấm ---
    for event_id in clicked_list:
        change_by_id[event_id] = total_minus_score / len(clicked_list)
    return change_by_id


def add_score(
    user_data: UserScoreState, event_id: int, score_value: float, now_time: float
) -> UserEventScore:
    # Cộng điểm cho 1 sự kiện của user (score âm thì là trừ điểm):
    # điểm mới = điểm cũ (đã giảm theo ngày tới now_time) + score, lưu lại lúc now_time.
    # Trả về: điểm của sự kiện sau khi cộng (để hàm gọi ghi thêm thông tin phụ)
    # Khóa trong JSON luôn là chuỗi nên đổi event_id sang chuỗi
    event_key: str = str(event_id)
    if event_key in user_data["scores"]:
        old_score: UserEventScore = user_data["scores"][event_key]
        old_value: float = reduce_score_by_time(old_score["value"], old_score["time"], now_time)
        # Chép lại các thông tin phụ của lần trước (đã mua chưa, ngày mua, lần xem gần nhất)
        new_score: UserEventScore = old_score.copy()
    else:
        old_value = 0.0
        new_score = UserEventScore(
            event_id=event_id,
            bought=False,
        )
    new_score["value"] = old_value + score_value
    new_score["time"] = now_time
    user_data["scores"][event_key] = new_score
    return new_score


# ================= API GỢI Ý ĐỌC ĐIỂM =================


# ================= WORKER TÍNH ĐIỂM TỪ LOG =================


def read_many_user_scores(
    user_id_list: list[int], saved_row_by_user: dict[int, dict]
) -> dict[int, UserScoreState]:
    # Đọc điểm của nhiều user cùng lúc (worker dùng khi tính 1 lô log),
    # đồng thời chụp lại các dòng điểm đúng như trong DB vào saved_row_by_user,
    # để lần ghi sau (save_many_user_scores) biết dòng nào đã đổi.
    # Trả về: dict user_id -> UserScoreState (user chưa có điểm thì dữ liệu rỗng)
    user_data_by_id: dict[int, UserScoreState] = read_user_score_data_list(user_id_list)
    user_id: int
    for user_id in user_data_by_id:
        saved_row_by_user[user_id] = make_score_row_dict(user_data_by_id[user_id])
    return user_data_by_id


def update_user_with_logs(user_data: UserScoreState, log_list: list[ActionLog | ShowLog]) -> None:
    # Tính điểm từ các log mới của 1 user (log đã xếp theo thời gian), sửa thẳng vào user_data:
    # cộng / trừ điểm, mở / đóng phiên gợi ý. Không đọc / ghi DB.
    score_dict: dict[str, UserEventScore] = user_data["scores"]
    session_dict: dict[str, RecommendationSession] = user_data["sessions"]

    log_data: ActionLog | ShowLog
    for log_data in log_list:
        log_time: float = log_data["time"]
        action_name: str = log_data["action"]

        # --- Bước 1: đóng các phiên đã tới lúc đóng, đổi điểm tại đúng lúc đóng phiên ---
        # Lúc đóng = SESSION_CLOSE_MINUTES phút sau lần tải trang cuối, hoặc sớm hơn (close_at)
        # nếu user đã mở lại mục "Gợi ý cho bạn" (F5, bấm sự kiện rồi quay lại)
        close_time_by_id: dict[str, float] = {}
        session_id: str
        for session_id in session_dict:
            session_data: RecommendationSession = session_dict[session_id]
            close_time: float = session_data["time"] + SESSION_CLOSE_MINUTES * 60
            if "close_at" in session_data:
                close_time = min(close_time, session_data["close_at"])
            if log_time >= close_time:
                close_time_by_id[session_id] = close_time
        for session_id in close_time_by_id:
            change_by_id: dict[int, float] = get_session_score_changes(session_dict[session_id])
            event_id: int
            for event_id in change_by_id:
                add_score(user_data, event_id, change_by_id[event_id], close_time_by_id[session_id])
            del session_dict[session_id]

        # --- Bước 2: SHOW = API gợi ý / tìm kiếm vừa cho user xem 1 trang sự kiện
        #     -> mở phiên, hoặc thêm trang vào phiên (bấm "Xem thêm" dùng lại mã phiên) ---
        if action_name == "SHOW":
            # action = SHOW thì chắc chắn là ShowLog (cast: báo cho trình kiểm tra kiểu biết điều đó)
            show_log: ShowLog = cast(ShowLog, log_data)
            session_kind: str = show_log.get("kind", "RECOMMEND")
            page_number: int = show_log.get("page", 0)
            session_id = show_log["session_id"]
            if session_id not in session_dict:
                session_dict[session_id] = RecommendationSession(
                    time=log_time, shown=[], clicked=[], pages=[], kind=session_kind
                )
            session_data = session_dict[session_id]
            page_list: list[int] = list(session_data.get("pages", []))
            if len(page_list) != len(session_data["shown"]):
                page_list = [0] * len(session_data["shown"])
            for event_id in show_log["shown_event_ids"]:
                if event_id not in session_data["shown"]:
                    session_data["shown"].append(event_id)
                    page_list.append(page_number)
            session_data["pages"] = page_list
            session_data["time"] = log_time
            # Mở part 0 mục "Gợi ý cho bạn": các phiên FEED cũ coi như xong, đóng sau
            # FEED_CLOSE_GRACE_SECONDS giây (chờ log VIEW của sự kiện vừa xem tới kịp)
            if session_kind == "FEED" and page_number == 0:
                other_session: RecommendationSession
                other_id: str
                for other_id, other_session in session_dict.items():
                    is_old_feed: bool = (
                        other_id != session_id and other_session.get("kind") == "FEED"
                    )
                    if is_old_feed and "close_at" not in other_session:
                        other_session["close_at"] = log_time + FEED_CLOSE_GRACE_SECONDS
            continue

        # --- Bước 3: VIEW = user xem sự kiện -> cộng điểm xem (chống F5) + thưởng tìm kiếm ---
        # Còn lại là VIEW / CHECKOUT / BUY: chắc chắn là ActionLog
        action_log: ActionLog = cast(ActionLog, log_data)
        event_id = action_log["event_id"]
        event_key: str = str(event_id)
        if action_name == "VIEW":
            # 3a. Chống F5: xem lại trong VIEW_REPEAT_MINUTES phút thì chỉ cộng phần cao hơn
            #     lần xem tốt nhất trong khoảng đó (lần 1: 1.08, lần 2: 3.00 -> chỉ cộng 1.92)
            view_score: float = get_view_score(action_log["view_seconds"])
            added_score: float = view_score
            window_start_time: float = log_time
            window_best_score: float = view_score
            is_in_view_window: bool = False
            if event_key in score_dict:
                old_score: UserEventScore = score_dict[event_key]
                if "view_window_start" in old_score:
                    if log_time - old_score["view_window_start"] < VIEW_REPEAT_MINUTES * 60:
                        is_in_view_window = True
            if is_in_view_window:
                window_start_time = old_score["view_window_start"]
                window_best_score = max(view_score, old_score["view_window_best"])
                added_score = max(0.0, view_score - old_score["view_window_best"])

            # 3b. Bấm từ kết quả tìm kiếm (xem đủ lâu, chưa được thưởng ở phiên tìm kiếm nào
            #     còn mở) -> cộng thêm SEARCH_CLICK_SCORE, nhớ vào danh sách "bonus" của phiên
            is_clicked_from_search: bool = False
            if action_log["session_id"] in session_dict:
                search_session: RecommendationSession = session_dict[action_log["session_id"]]
                if search_session.get("kind") == "SEARCH" and event_id in search_session["shown"]:
                    if action_log["view_seconds"] >= MISCLICK_SECONDS:
                        is_clicked_from_search = True
            if is_clicked_from_search:
                has_search_bonus: bool = False
                for other_session in session_dict.values():
                    if event_id in other_session.get("bonus", []):
                        has_search_bonus = True
                if has_search_bonus == False:
                    search_session["bonus"] = search_session.get("bonus", []) + [event_id]
                    added_score = added_score + SEARCH_CLICK_SCORE

            # 3c. Cộng điểm, nhớ khoảng xem hiện tại
            event_score: UserEventScore = add_score(user_data, event_id, added_score, log_time)
            event_score["view_window_start"] = window_start_time
            event_score["view_window_best"] = window_best_score

        # --- Bước 4: CHECKOUT / BUY -> cộng điểm cố định; BUY nhớ thêm đã mua và ngày mua ---
        else:
            action_score: float = 0.0
            if action_name == "CHECKOUT":
                action_score = CHECKOUT_SCORE
            elif action_name == "BUY":
                action_score = BUY_SCORE
            event_score = add_score(user_data, event_id, action_score, log_time)
            if action_name == "BUY":
                event_score["bought"] = True
                event_score["bought_time"] = log_time

        # --- Bước 5: hành động đến từ 1 phiên gợi ý -> đánh dấu card đó đã được bấm
        #     (không bị trừ điểm khi đóng phiên) ---
        if log_data["session_id"] in session_dict:
            clicked_list: list[int] = session_dict[log_data["session_id"]]["clicked"]
            if event_id not in clicked_list:
                clicked_list.append(event_id)


def save_many_user_scores(
    user_data_list: list[UserScoreState], saved_row_by_user: dict[int, dict], now_time: float
) -> int:
    # Dọn điểm quá nhỏ rồi ghi điểm của nhiều user vào DB trong 1 giao dịch.
    # Chỉ ghi dòng điểm đã thay đổi so với lần ghi trước (saved_row_by_user),
    # vì trong 3 giây mỗi user thường chỉ đổi điểm vài sự kiện.
    # Trả về: số dòng điểm đã ghi (thêm / sửa / xóa). saved_row_by_user được cập nhật sau khi ghi
    changed_row_list: list[tuple] = []
    deleted_key_list: list[tuple[int, int]] = []
    new_row_dict_by_user: dict[int, dict[str, tuple]] = {}
    user_data: UserScoreState
    for user_data in user_data_list:
        user_id: int = user_data["user_id"]

        # --- Bước 1: xóa sự kiện có điểm (đã giảm theo ngày) gần bằng 0,
        #     trừ sự kiện mới mua trong BUY_MEMORY_DAYS ngày (vẫn cần làm gốc gợi ý) ---
        score_dict: dict[str, UserEventScore] = user_data["scores"]
        event_key: str
        for event_key in list(score_dict):
            event_score: UserEventScore = score_dict[event_key]
            current_score: float = reduce_score_by_time(
                event_score["value"], event_score["time"], now_time
            )
            is_recently_bought: bool = False
            if "bought_time" in event_score:
                if now_time - event_score["bought_time"] < BUY_MEMORY_DAYS * SECONDS_PER_DAY:
                    is_recently_bought = True
            if abs(current_score) < SCORE_REMOVE_BELOW and is_recently_bought == False:
                del score_dict[event_key]

        # --- Bước 2: so với lần ghi trước, lọc ra dòng mới / đã đổi / đã bị xóa ---
        new_row_dict: dict[str, tuple] = make_score_row_dict(user_data)
        old_row_dict: dict[str, tuple] = saved_row_by_user.get(user_id, {})
        for event_key in new_row_dict:
            if old_row_dict.get(event_key) != new_row_dict[event_key]:
                changed_row_list.append(new_row_dict[event_key])
        for event_key in old_row_dict:
            if event_key not in new_row_dict:
                deleted_key_list.append((user_id, int(event_key)))
        new_row_dict_by_user[user_id] = new_row_dict

    # --- Bước 3: ghi vào DB (lỗi thì báo ra ngoài, saved_row_by_user giữ nguyên) ---
    save_score_changes(changed_row_list, deleted_key_list, user_data_list)

    # --- Bước 4: ghi xong mới nhớ lại các dòng hiện có trong DB ---
    for user_id in new_row_dict_by_user:
        saved_row_by_user[user_id] = new_row_dict_by_user[user_id]
    return len(changed_row_list) + len(deleted_key_list)
