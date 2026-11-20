# Cách tính điểm user thích 1 sự kiện (giải thích: docs/CONG_THUC_DIEM_YEU_THICH.md)
#
#   Xem sự kiện       : + VIEW_SCORE + điểm thưởng theo số giây xem (xem dưới MISCLICK_SECONDS giây chỉ được MISCLICK_SCORE)
#   Bắt đầu đặt vé    : + CHECKOUT_SCORE
#   Mua vé thành công : + BUY_SCORE, và đánh dấu "bought" = True
#   Bỏ qua gợi ý      : - SKIP_MINUS_SCORE (sự kiện có trong phiên gợi ý mà user không bấm vào)
#   Giảm theo ngày    : điểm bây giờ = điểm cũ * 0.5 ^ (số ngày đã qua / DAYS_TO_HALF_SCORE)
#
# Mỗi sự kiện chỉ lưu 2 số: value (điểm) và time (lúc lưu điểm đó).
# Khi có điểm mới: value = điểm cũ (đã giảm tới bây giờ) + điểm mới, time = bây giờ.

# thư viện chuẩn Python: os - làm việc với file và đường dẫn
import os
# thư viện chuẩn Python: json - đọc/ghi file điểm dạng JSON
import json
# thư viện chuẩn Python: time - chờ 1 chút rồi thử lại khi file đang bị chương trình khác mở
import time
# từ file: config.py - các con số để tính điểm và thư mục score
from config import (
    VIEW_SCORE, VIEW_TIME_SCORE_MAX, VIEW_TIME_MAX_SECONDS, MISCLICK_SECONDS, MISCLICK_SCORE,
    CHECKOUT_SCORE, BUY_SCORE, DAYS_TO_HALF_SCORE, SESSION_CLOSE_MINUTES, SKIP_MINUS_SCORE, SCORE_REMOVE_BELOW, SCORE_FOLDER,
)

SECONDS_PER_DAY = 86400

# Đổi tên file điểm bị lỗi (Windows: file đang bị mở) thì thử lại bấy nhiêu lần, mỗi lần cách nhau bấy nhiêu giây
REPLACE_TRY_COUNT = 20
REPLACE_WAIT_SECONDS = 0.05


def reduce_score_by_time(score, from_time, to_time):
    # Điểm giảm dần theo ngày: cứ DAYS_TO_HALF_SCORE ngày thì còn một nửa
    if to_time <= from_time:
        return score

    passed_days = (to_time - from_time) / SECONDS_PER_DAY
    keep_part = 0.5 ** (passed_days / DAYS_TO_HALF_SCORE)
    return score * keep_part


def add_score(user_data, event_id, score, now_time):
    # Cộng điểm cho 1 sự kiện của user (score âm thì là trừ điểm)
    # Khóa trong JSON luôn là chuỗi nên đổi event_id sang chuỗi
    event_key = str(event_id)
    score_dict = user_data["scores"]

    old_bought = False
    if event_key in score_dict:
        old_item = score_dict[event_key]
        old_score = reduce_score_by_time(old_item["value"], old_item["time"], now_time)
        # Giữ lại dấu "đã mua" của lần trước (file cũ có thể chưa có khóa "bought")
        if "bought" in old_item:
            old_bought = old_item["bought"]
    else:
        old_score = 0.0

    score_dict[event_key] = {"value": old_score + score, "time": now_time, "bought": old_bought}


def get_view_score(view_seconds):
    # Điểm cho 1 lần xem trang chi tiết sự kiện: xem càng lâu càng nhiều điểm, nhưng có mức tối đa
    if view_seconds < MISCLICK_SECONDS:
        return MISCLICK_SCORE

    used_seconds = view_seconds
    if used_seconds > VIEW_TIME_MAX_SECONDS:
        used_seconds = VIEW_TIME_MAX_SECONDS

    return VIEW_SCORE + VIEW_TIME_SCORE_MAX * used_seconds / VIEW_TIME_MAX_SECONDS


def get_action_score(log_data):
    # Điểm cộng cho 1 hành động của user: VIEW tính theo số giây xem, CHECKOUT và BUY là điểm cố định
    action = log_data["action"]
    if action == "VIEW":
        return get_view_score(log_data["view_seconds"])
    if action == "CHECKOUT":
        return CHECKOUT_SCORE
    if action == "BUY":
        return BUY_SCORE
    return 0.0


def close_old_sessions(user_data, now_time):
    # Đóng các phiên gợi ý đã quá SESSION_CLOSE_MINUTES phút.
    # Sự kiện nào có trong phiên mà user không bấm vào thì bị trừ SKIP_MINUS_SCORE điểm.
    session_dict = user_data["sessions"]
    close_seconds = SESSION_CLOSE_MINUTES * 60

    # --- Giai đoạn 1: lọc ra các phiên đã quá giờ ---
    old_session_id_list = []
    for session_id in session_dict:
        session_data = session_dict[session_id]
        if now_time - session_data["time"] >= close_seconds:
            old_session_id_list.append(session_id)

    # --- Giai đoạn 2: trừ điểm các sự kiện bị bỏ qua rồi xóa phiên ---
    for session_id in old_session_id_list:
        session_data = session_dict[session_id]

        # Lọc ra sự kiện được gợi ý (shown) mà không được bấm (clicked)
        skipped_event_id_list = []
        for event_id in session_data["shown"]:
            if event_id not in session_data["clicked"]:
                skipped_event_id_list.append(event_id)

        # Trừ điểm tại đúng lúc phiên hết giờ
        close_time = session_data["time"] + close_seconds
        for event_id in skipped_event_id_list:
            add_score(user_data, event_id, -SKIP_MINUS_SCORE, close_time)

        del session_dict[session_id]


def update_user_with_logs(user_data, log_list):
    # Xử lý lần lượt các log của 1 user (log đã xếp theo thứ tự thời gian)

    for log_data in log_list:
        log_time = log_data["time"]

        # --- Bước 1: đóng các phiên cũ đã quá giờ trước khi xử lý log này ---
        close_old_sessions(user_data, log_time)

        # --- Bước 2: log SHOW = API gợi ý vừa cho user xem 1 danh sách sự kiện -> lưu lại phiên ---
        if log_data["action"] == "SHOW":
            user_data["sessions"][log_data["session_id"]] = {
                "time": log_time,
                "shown": log_data["shown_event_ids"],
                "clicked": [],
            }

        # --- Bước 3: VIEW / CHECKOUT / BUY = user làm gì đó với 1 sự kiện -> cộng điểm ---
        # Nếu hành động đến từ 1 phiên gợi ý thì đánh dấu sự kiện đó đã được bấm (không bị trừ điểm)
        else:
            score = get_action_score(log_data)
            add_score(user_data, log_data["event_id"], score, log_time)

            if log_data["action"] == "BUY":
                event_key = str(log_data["event_id"])
                user_data["scores"][event_key]["bought"] = True

            session_id = log_data["session_id"]
            if session_id in user_data["sessions"]:
                session_data = user_data["sessions"][session_id]
                if log_data["event_id"] not in session_data["clicked"]:
                    session_data["clicked"].append(log_data["event_id"])


def remove_small_scores(user_data, now_time):
    # Xóa các sự kiện có điểm (đã giảm theo ngày) gần bằng 0 để file luôn gọn
    score_dict = user_data["scores"]

    # --- Giai đoạn 1: lọc ra các sự kiện có điểm quá nhỏ ---
    small_event_key_list = []
    for event_key in score_dict:
        score_item = score_dict[event_key]
        score_now = reduce_score_by_time(score_item["value"], score_item["time"], now_time)
        if abs(score_now) < SCORE_REMOVE_BELOW:
            small_event_key_list.append(event_key)

    # --- Giai đoạn 2: xóa ---
    for event_key in small_event_key_list:
        del score_dict[event_key]


def get_user_file_path(user_id):
    # Đường dẫn file điểm của 1 user, ví dụ: log_data/score/user_5.json
    return os.path.join(SCORE_FOLDER, "user_" + str(user_id) + ".json")


def read_user_file(user_id):
    # Đọc file điểm của user, chưa có file thì trả về dữ liệu rỗng
    file_path = get_user_file_path(user_id)

    # hàm thư viện os: kiểm tra file có tồn tại không
    if os.path.exists(file_path) == False:
        return {"user_id": user_id, "last_batch_name": "", "scores": {}, "sessions": {}}

    with open(file_path, "r", encoding="utf-8") as file:
        # hàm thư viện json: đọc file JSON thành dict
        return json.load(file)


def write_user_file(user_data):
    # Ghi file .tmp trước rồi đổi tên, để API không bao giờ đọc phải file đang ghi dở
    file_path = get_user_file_path(user_data["user_id"])
    temp_path = file_path + ".tmp"

    with open(temp_path, "w", encoding="utf-8") as file:
        # hàm thư viện json: ghi dict ra file JSON
        json.dump(user_data, file, ensure_ascii=False)

    # Trên Windows, nếu chương trình khác đang mở file (API đang đọc, phần mềm diệt virus đang quét)
    # thì đổi tên bị báo PermissionError. Khi đó chờ 1 chút rồi thử lại, tối đa REPLACE_TRY_COUNT lần.
    for try_number in range(REPLACE_TRY_COUNT):
        try:
            # hàm thư viện os: đổi tên file (thay file cũ trong 1 bước)
            os.replace(temp_path, file_path)
            return
        except PermissionError:
            # hàm thư viện time: chờ 1 chút cho chương trình kia đóng file
            time.sleep(REPLACE_WAIT_SECONDS)

    # Thử hết số lần mà vẫn lỗi thì báo lỗi ra ngoài (worker sẽ thử lại cả file lô sau)
    os.replace(temp_path, file_path)


def get_user_score_list(user_id, now_time):
    # Trả về danh sách [điểm bây giờ, event_id, đã mua hay chưa] của user, điểm cao đứng trước
    user_data = read_user_file(user_id)
    score_dict = user_data["scores"]

    score_list = []
    for event_key in score_dict:
        score_item = score_dict[event_key]
        score_now = reduce_score_by_time(score_item["value"], score_item["time"], now_time)

        bought = False
        if "bought" in score_item:
            bought = score_item["bought"]

        score_list.append([score_now, int(event_key), bought])

    # Sắp xếp giảm dần theo điểm (số đầu tiên của mỗi cặp là điểm)
    score_list.sort(reverse=True)
    return score_list
