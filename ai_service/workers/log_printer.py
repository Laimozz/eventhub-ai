# In log ra màn hình worker cho dễ đọc khi trình bày: mỗi log mới hiện 1 dòng
# "lúc nào, user nào, làm gì", kèm điểm sự kiện trước -> sau và lý do.
#
# Ví dụ 1 file lô in ra (rút gọn):
#
#   ══════ LOG MỚI · batch_1764393600123456789.batch · 5 log · 1 user ══════
#   ┌─ User 5 · 5 log
#   │ 29/11 12:20:00  SHOW      Gợi ý 3 card: 12, 34, 7 -> mở phiên 634a348e (hết hạn 29/11 12:50:00)
#   │ 29/11 12:20:10  VIEW      Sự kiện 12 · xem 5s -> 1.08 điểm, lần xem đầu trong 30 phút
#   │                           bấm từ card #1 của phiên 634a348e -> card này không bị trừ điểm
#   │                           điểm sự kiện 12: 0.00 -> 1.08 (+1.08)
#   │ 29/11 12:21:00  VIEW      Sự kiện 12 · xem 120s -> 3.00 điểm, lần tốt nhất trước đó 1.08
#   │                           -> chỉ cộng phần chênh (chống F5)
#   │                           ...
#   │ 29/11 12:30:00  BUY       Sự kiện 34 · mua vé thành công -> +10.00, đánh dấu đã mua
#   │                           điểm sự kiện 34: 4.00 -> 14.00 (+10.00)
#   │ 29/11 12:53:20  VIEW      Sự kiện 99 · xem 2s -> 0.20 điểm (dưới 3s, coi như bấm nhầm)
#   │                           ⏱ đóng phiên 634a348e (quá 30 phút), trừ card không được bấm:
#   │                              part 0: 2 card lướt qua, mỗi card -0.02 x 1 = -0.02 (12, 7)
#   │                           điểm sự kiện 99: 0.00 -> 0.20 (+0.20)
#   └─ Điểm cao nhất: #34 14.00 (đã mua) · #12 3.00 · #99 0.20 · #7 -0.15
#
# Không sửa cách tính điểm: vẫn gọi update_user_with_logs (services/score_service.py),
# chỉ gọi từng log một rồi so điểm trước / sau. Kết quả giống hệt gọi cả danh sách 1 lần,
# vì update_user_with_logs xử lý lần lượt từng log và mọi trạng thái đều nằm trong user_data.

# thư viện chuẩn Python: threading - khóa in (nhiều thread worker in cùng lúc không bị lẫn dòng)
import threading

# thư viện chuẩn Python: time - đổi thời gian log thành giờ:phút:giây
import time

# thư viện chuẩn Python: typing - cast báo cho trình kiểm tra kiểu biết kiểu thật của biến
from typing import cast

# từ file: config.py - các con số của công thức điểm
from config import (
    MISCLICK_SECONDS,
    VIEW_REPEAT_MINUTES,
    CHECKOUT_SCORE,
    BUY_SCORE,
    SESSION_CLOSE_MINUTES,
    SKIP_MINUS_SCORE,
    SEARCH_CLICK_SCORE,
    FEED_CLOSE_GRACE_SECONDS,
)

# từ file: dto/log_dto.py, models/score_model.py - cấu trúc 1 log, cấu trúc điểm user
from dto.log_dto import ActionLog, ShowLog
from models.score_model import UserScoreState

# từ file: services/score_service.py - tính điểm từ log, giảm điểm theo ngày, điểm 1 lần xem
from services.score_service import (
    update_user_with_logs,
    reduce_score_by_time,
    get_view_score,
    get_session_score_changes,
)

# ====== Hằng số chỉ dùng trong file này ======
# Cuối mỗi user in bấy nhiêu sự kiện có điểm cao nhất
LOG_PRINT_TOP_EVENTS = 5

# Các thread worker dùng chung 1 khóa: thread nào in thì in trọn khối của mình rồi mới tới thread khác
print_lock = threading.Lock()

# Lề của các dòng giải thích (thẳng cột với chữ sau tên hành động)
DETAIL_INDENT = "│" + " " * 27


def format_clock(log_time: float) -> str:
    # Nhận: thời gian (giây tính từ 1970). Trả về: chuỗi "ngày/tháng giờ:phút:giây" theo giờ máy
    return time.strftime("%d/%m %H:%M:%S", time.localtime(log_time))


def format_session(session_id: str) -> str:
    # Mã phiên dài 32 ký tự, chỉ in 8 ký tự đầu cho gọn
    return session_id[:8]


def format_change(before: float, after: float) -> str:
    # Nhận: điểm trước, điểm sau. Trả về: "1.08 -> 3.00 (+1.92)"
    return f"{before:.2f} -> {after:.2f} ({after - before:+.2f})"


def take_snapshot(user_data: UserScoreState, at_time: float) -> tuple[dict, dict]:
    # Chụp lại điểm và các phiên đang mở của user tại 1 thời điểm (để so trước / sau 1 log)
    # Nhận: điểm của user, thời điểm cần tính điểm
    # Trả về: (dict event_id chuỗi -> điểm tại at_time,
    #          dict session_id -> {"shown": [...], "clicked": [...]} chép riêng ra)
    score_by_event = {}
    for event_key in user_data["scores"]:
        score_item = user_data["scores"][event_key]
        score_by_event[event_key] = reduce_score_by_time(
            score_item["value"], score_item["time"], at_time
        )

    session_by_id = {}
    for session_id in user_data["sessions"]:
        session_data = user_data["sessions"][session_id]
        # Trang của từng card. Phiên cũ chưa có "pages" thì coi như 1 trang
        page_list = list(session_data.get("pages", []))
        if len(page_list) != len(session_data["shown"]):
            page_list = [0] * len(session_data["shown"])
        # list(...): chép ra list mới, log sau có thêm card vào clicked cũng không đổi bản chụp này
        session_by_id[session_id] = {
            "shown": list(session_data["shown"]),
            "clicked": list(session_data["clicked"]),
            "pages": page_list,
            "kind": session_data.get("kind", "RECOMMEND"),
            "bonus": list(session_data.get("bonus", [])),
            "close_at": session_data.get("close_at"),
        }
    return score_by_event, session_by_id


def describe_view(user_data: UserScoreState, log_data: ActionLog) -> str:
    # Giải thích điểm của 1 lần xem (gọi TRƯỚC khi cộng điểm, để còn đọc được cửa sổ chống F5 cũ)
    # Nhận: điểm của user, log VIEW. Trả về: 1 câu giải thích
    view_seconds = log_data["view_seconds"]
    view_score = get_view_score(view_seconds)
    text = f"Sự kiện {log_data['event_id']} · xem {view_seconds}s -> {view_score:.2f} điểm"
    if view_seconds < MISCLICK_SECONDS:
        text = text + f" (dưới {MISCLICK_SECONDS}s, coi như bấm nhầm)"

    # Còn trong cửa sổ chống F5 không (cùng điều kiện với bước 3a của update_user_with_logs)
    score_item = user_data["scores"].get(str(log_data["event_id"]))
    in_window = False
    if score_item is not None and "view_window_start" in score_item:
        if log_data["time"] - score_item["view_window_start"] < VIEW_REPEAT_MINUTES * 60:
            in_window = True

    if in_window == False or score_item is None:
        return text + f", lần xem đầu trong {VIEW_REPEAT_MINUTES} phút"
    best_score: float = score_item["view_window_best"]
    if view_score <= best_score:
        return text + f", không hơn lần tốt nhất {best_score:.2f} -> không cộng (chống F5)"
    return text + f", lần tốt nhất trước đó {best_score:.2f} -> chỉ cộng phần chênh (chống F5)"


def describe_action(user_data: UserScoreState, log_data: ActionLog | ShowLog) -> str:
    # Câu giải thích chính của 1 log (in ngay sau tên hành động)
    # Nhận: điểm của user (trước khi tính log này), 1 log. Trả về: 1 câu
    action: str = log_data["action"]
    if action == "SHOW":
        # action = SHOW thì chắc chắn là ShowLog (cast: báo cho trình kiểm tra kiểu biết điều đó)
        log_data = cast(ShowLog, log_data)
        id_text = ", ".join(str(event_id) for event_id in log_data["shown_event_ids"])
        close_clock = format_clock(log_data["time"] + SESSION_CLOSE_MINUTES * 60)
        session_text = format_session(log_data["session_id"])
        card_count = len(log_data["shown_event_ids"])
        if log_data.get("kind", "RECOMMEND") == "SEARCH":
            return (
                f"Tìm kiếm ra {card_count} kết quả: {id_text}"
                f" -> mở phiên tìm kiếm {session_text} (hết hạn {close_clock})"
            )
        page = log_data.get("page", 0)
        kind = log_data.get("kind", "RECOMMEND")
        if kind != "FEED":
            return (
                f"Gợi ý {card_count} card: {id_text}"
                f" -> mở phiên {session_text} (hết hạn {close_clock})"
            )
        if page == 0:
            return (
                f"Gợi ý cho bạn, part 0 ({card_count} card): {id_text}"
                f" -> mở phiên {session_text} (hết hạn {close_clock})"
            )
        return (
            f"Bấm Xem thêm -> part {page} ({card_count} card): {id_text}"
            f" -> phiên {session_text}, gia hạn tới {close_clock}"
        )
    # Còn lại là VIEW / CHECKOUT / BUY: chắc chắn là ActionLog
    action_log: ActionLog = cast(ActionLog, log_data)
    if action == "VIEW":
        return describe_view(user_data, action_log)
    if action == "CHECKOUT":
        return f"Sự kiện {action_log['event_id']} · bắt đầu đặt vé -> +{CHECKOUT_SCORE:.2f}"
    if action == "BUY":
        return (
            f"Sự kiện {action_log['event_id']} · mua vé thành công"
            f" -> +{BUY_SCORE:.2f}, đánh dấu đã mua"
        )
    return f"Hành động lạ '{action}' -> không cộng điểm"


def describe_closed_sessions(
    before_sessions: dict, after_sessions: dict, before_scores: dict, after_scores: dict
) -> list[str]:
    # Các phiên vừa bị đóng khi tính log này, card nào bị trừ / được cộng bao nhiêu
    # Nhận: phiên và điểm trước / sau log. Trả về: các dòng cần in
    line_list = []
    for session_id in before_sessions:
        if session_id in after_sessions:
            continue
        session_data = before_sessions[session_id]
        change_by_id = get_session_score_changes(session_data)
        reason = f"quá {SESSION_CLOSE_MINUTES} phút"
        if session_data["close_at"] is not None:
            reason = "user đã mở lại mục Gợi ý cho bạn"
        title = f"{DETAIL_INDENT}⏱ đóng phiên {format_session(session_id)} ({reason})"
        if session_data["kind"] == "SEARCH":
            line_list.append(title + ": phiên tìm kiếm -> không trừ điểm")
            continue
        if len(change_by_id) == 0:
            line_list.append(title + ": không bấm card nào -> không đổi điểm")
            continue
        page_list = session_data["pages"]
        deepest_page = 0
        for index in range(len(session_data["shown"])):
            if session_data["shown"][index] in session_data["clicked"]:
                deepest_page = max(deepest_page, page_list[index])
        line_list.append(
            title + f": card được bấm sâu nhất ở part {deepest_page},"
            " trừ card lướt qua ở part đó và các part trước, cộng đúng bấy nhiêu cho card được bấm"
        )
        # Gom theo part: mỗi part 1 dòng
        skipped_by_page: dict[int, list[int]] = {}  # {part: các sự kiện bị lướt qua ở part đó}
        clicked_text_list: list[str] = []
        for index in range(len(session_data["shown"])):
            event_id = session_data["shown"][index]
            if event_id not in change_by_id:
                continue
            change = change_by_id[event_id]
            if change < 0:
                if page_list[index] not in skipped_by_page:
                    skipped_by_page[page_list[index]] = []
                skipped_by_page[page_list[index]].append(event_id)
            else:
                clicked_text_list.append(
                    f"sự kiện {event_id} (part {page_list[index]}) {change:+.2f}"
                )
        for page in sorted(skipped_by_page):
            id_list = skipped_by_page[page]
            times = deepest_page - page + 1
            id_text = ", ".join(str(event_id) for event_id in id_list)
            line_list.append(
                f"{DETAIL_INDENT}   part {page}: {len(id_list)} card lướt qua, mỗi card"
                f" -{SKIP_MINUS_SCORE:.2f} x {times} = {-SKIP_MINUS_SCORE * times:+.2f} ({id_text})"
            )
        line_list.append(f"{DETAIL_INDENT}   được bấm: " + " · ".join(clicked_text_list))
    return line_list


def describe_click(log_data: ActionLog, before_sessions: dict, after_sessions: dict) -> str:
    # Hành động này có được đánh dấu "đã bấm" trong 1 phiên gợi ý không
    # Nhận: log hành động, các phiên sau khi tính log. Trả về: 1 dòng ("" nếu không đến từ gợi ý)
    session_id = log_data["session_id"]
    if session_id == "":
        return ""
    if session_id not in after_sessions:
        return (
            f"{DETAIL_INDENT}phiên {format_session(session_id)} đã đóng hoặc không tồn tại"
            " -> không đánh dấu đã bấm"
        )
    shown_list = after_sessions[session_id]["shown"]
    if log_data["event_id"] not in shown_list:
        return ""
    position = shown_list.index(log_data["event_id"]) + 1
    if after_sessions[session_id]["kind"] == "SEARCH":
        before_bonus = before_sessions.get(session_id, {}).get("bonus", [])
        if log_data["event_id"] in after_sessions[session_id]["bonus"] and log_data[
            "event_id"
        ] not in before_bonus:
            return (
                f"{DETAIL_INDENT}bấm từ kết quả #{position} của phiên tìm kiếm"
                f" {format_session(session_id)} -> thưởng +{SEARCH_CLICK_SCORE:.2f}"
            )
        return (
            f"{DETAIL_INDENT}bấm từ kết quả #{position} của phiên tìm kiếm"
            f" {format_session(session_id)} -> không thưởng thêm (xem dưới {MISCLICK_SECONDS}s"
            " hoặc đã được thưởng trong 30 phút qua)"
        )
    page = after_sessions[session_id]["pages"][position - 1]
    return (
        f"{DETAIL_INDENT}bấm từ card #{position} (part {page}) của phiên {format_session(session_id)}"
        " -> card này không bị trừ điểm"
    )


def update_one_log_and_describe(
    user_data: UserScoreState, log_data: ActionLog | ShowLog
) -> list[str]:
    # Tính điểm cho 1 log (gọi update_user_with_logs) và trả về các dòng giải thích
    # Nhận: điểm của user, 1 log. Trả về: các dòng cần in (user_data được cập nhật như bình thường)
    log_time = log_data["time"]
    action = log_data["action"]

    # --- Bước 1: chụp lại trước khi tính, viết câu giải thích chính ---
    before_scores, before_sessions = take_snapshot(user_data, log_time)
    main_text = describe_action(user_data, log_data)

    # --- Bước 2: tính điểm đúng như worker vẫn làm ---
    update_user_with_logs(user_data, [log_data])

    # --- Bước 3: chụp lại sau khi tính, so 2 bản chụp ---
    after_scores, after_sessions = take_snapshot(user_data, log_time)
    line_list = [f"│ {format_clock(log_time)}  {action:<9} {main_text}"]
    # Đúng thứ tự worker làm: đóng phiên cũ trước, rồi mới tính hành động
    line_list.extend(
        describe_closed_sessions(before_sessions, after_sessions, before_scores, after_scores)
    )
    # Part 0 mới của mục "Gợi ý cho bạn": các phiên FEED cũ được hẹn giờ đóng
    for session_id in after_sessions:
        old_session = before_sessions.get(session_id)
        close_at = after_sessions[session_id]["close_at"]
        if old_session is not None and old_session["close_at"] is None and close_at is not None:
            line_list.append(
                f"{DETAIL_INDENT}user mở lại mục Gợi ý cho bạn -> phiên {format_session(session_id)}"
                f" sẽ đóng và tính điểm lúc {format_clock(close_at)}"
                f" (chờ {FEED_CLOSE_GRACE_SECONDS}s cho log VIEW tới kịp)"
            )
    if action != "SHOW":
        # Không phải SHOW thì chắc chắn là ActionLog
        action_log: ActionLog = cast(ActionLog, log_data)
        click_line = describe_click(action_log, before_sessions, after_sessions)
        if click_line != "":
            line_list.append(click_line)
        event_key = str(action_log["event_id"])
        before = before_scores.get(event_key, 0.0)
        after = after_scores.get(event_key, 0.0)
        line_list.append(
            f"{DETAIL_INDENT}điểm sự kiện {action_log['event_id']}: {format_change(before, after)}"
        )
    return line_list


def describe_top_events(user_data: UserScoreState, now_time: float) -> str:
    # Dòng cuối của mỗi user: các sự kiện có điểm cao nhất lúc này
    # Nhận: điểm của user, thời điểm tính. Trả về: 1 dòng
    score_list = []
    for event_key in user_data["scores"]:
        score_item = user_data["scores"][event_key]
        score_now = reduce_score_by_time(score_item["value"], score_item["time"], now_time)
        score_list.append([score_now, event_key, score_item.get("bought", False)])
    if len(score_list) == 0:
        return "└─ Chưa có điểm sự kiện nào"
    score_list.sort(reverse=True)

    part_list = []
    for score_row in score_list[:LOG_PRINT_TOP_EVENTS]:
        text = f"#{score_row[1]} {score_row[0]:.2f}"
        if score_row[2] == True:
            text = text + " (đã mua)"
        part_list.append(text)
    return "└─ Điểm cao nhất: " + " · ".join(part_list)


def update_user_and_describe(
    user_data: UserScoreState, log_list: list[ActionLog | ShowLog], print_budget: int
) -> tuple[list[str], int]:
    # Tính điểm các log của 1 user trong 1 file lô, in tối đa print_budget log
    # (log sau đó vẫn tính điểm bình thường, chỉ không in).
    # Nhận: điểm của user, các log của user (đã xếp theo thời gian), số log còn được in
    # Trả về: (các dòng cần in, số log đã in)
    if print_budget <= 0:
        update_user_with_logs(user_data, log_list)
        return [], 0

    line_list = [f"┌─ User {user_data['user_id']} · {len(log_list)} log"]
    printed_count = 0
    for index in range(len(log_list)):
        if printed_count >= print_budget:
            # Hết lượt in: tính nốt các log còn lại 1 lần
            update_user_with_logs(user_data, log_list[index:])
            line_list.append(f"│ ... còn {len(log_list) - index} log của user này (không in)")
            break
        line_list.extend(update_one_log_and_describe(user_data, log_list[index]))
        printed_count = printed_count + 1

    last_time = log_list[len(log_list) - 1]["time"]
    line_list.append(describe_top_events(user_data, last_time))
    return line_list, printed_count


def print_batch(file_name: str, total_log_count: int, user_count: int, line_list: list[str]):
    # In trọn 1 khối cho 1 file lô (giữ khóa để thread khác không in chen vào giữa)
    # Nhận: tên file lô, tổng số log, số user, các dòng đã chuẩn bị
    header = f"══════ LOG MỚI · {file_name} · {total_log_count} log · {user_count} user ══════"
    text = "\n".join([header] + line_list) + "\n"
    with print_lock:
        print(text, flush=True)
