# Công thức điểm yêu thích của user với từng sự kiện (giải thích chi tiết: docs/CONG_THUC_DIEM_YEU_THICH.md)
#
#   Điểm 1 lần VIEW  = VIEW_POINT + DWELL_POINT_MAX * min(dwell, DWELL_MAX_SECONDS) / DWELL_MAX_SECONDS
#                      (xem dưới BOUNCE_SECONDS giây thì chỉ được BOUNCE_POINT)
#   Bỏ qua gợi ý     = - SKIP_PENALTY (sự kiện có trong phiên gợi ý nhưng user không bấm vào)
#   Giảm theo thời gian: điểm_bây_giờ = điểm_cũ * 0.5 ^ (số_ngày_trôi_qua / HALF_LIFE_DAYS)
#
# Mỗi sự kiện chỉ cần lưu 2 số: value (điểm tại thời điểm time) và time.
# Khi có điểm mới: value = điểm_cũ_đã_giảm_tới_bây_giờ + điểm_mới, time = bây giờ.

# thư viện chuẩn Python: os - làm việc với file và đường dẫn
import os
# thư viện chuẩn Python: json - đọc/ghi file điểm dạng JSON
import json
# từ file: config.py - các hệ số của công thức và thư mục score
from config import (
    VIEW_POINT, DWELL_POINT_MAX, DWELL_MAX_SECONDS, BOUNCE_SECONDS, BOUNCE_POINT,
    HALF_LIFE_DAYS, SESSION_CLOSE_MINUTES, SKIP_PENALTY, SCORE_REMOVE_BELOW, SCORE_FOLDER,
)

SECONDS_PER_DAY = 86400


def decay_value(value, from_time, to_time):
    # Giảm điểm theo thời gian: cứ HALF_LIFE_DAYS ngày thì còn một nửa
    if to_time <= from_time:
        return value

    passed_days = (to_time - from_time) / SECONDS_PER_DAY
    keep_ratio = 0.5 ** (passed_days / HALF_LIFE_DAYS)
    return value * keep_ratio


def add_point(user_data, event_id, point, now_time):
    # Cộng (hoặc trừ nếu point âm) điểm cho 1 sự kiện của user
    # Khóa trong JSON luôn là chuỗi nên đổi event_id sang chuỗi
    event_key = str(event_id)
    score_dict = user_data["scores"]

    if event_key in score_dict:
        old_item = score_dict[event_key]
        old_value = decay_value(old_item["value"], old_item["time"], now_time)
    else:
        old_value = 0.0

    score_dict[event_key] = {"value": old_value + point, "time": now_time}


def get_view_point(dwell_seconds):
    # Điểm cho 1 lần xem trang chi tiết sự kiện, xem càng lâu càng nhiều điểm (có giới hạn)
    if dwell_seconds < BOUNCE_SECONDS:
        return BOUNCE_POINT

    used_seconds = dwell_seconds
    if used_seconds > DWELL_MAX_SECONDS:
        used_seconds = DWELL_MAX_SECONDS

    return VIEW_POINT + DWELL_POINT_MAX * used_seconds / DWELL_MAX_SECONDS


def close_expired_sessions(user_data, now_time):
    # Đóng các phiên gợi ý đã quá SESSION_CLOSE_MINUTES phút.
    # Sự kiện nào có trong phiên mà user không bấm vào thì bị trừ SKIP_PENALTY điểm.
    session_dict = user_data["sessions"]
    close_seconds = SESSION_CLOSE_MINUTES * 60

    # --- Giai đoạn 1: lọc ra các phiên đã hết hạn ---
    expired_session_id_list = []
    for session_id in session_dict:
        session_data = session_dict[session_id]
        if now_time - session_data["time"] >= close_seconds:
            expired_session_id_list.append(session_id)

    # --- Giai đoạn 2: trừ điểm các sự kiện bị bỏ qua rồi xóa phiên ---
    for session_id in expired_session_id_list:
        session_data = session_dict[session_id]

        # Lọc ra sự kiện được gợi ý nhưng không được bấm
        skipped_event_id_list = []
        for event_id in session_data["shown"]:
            if event_id not in session_data["clicked"]:
                skipped_event_id_list.append(event_id)

        # Trừ điểm tại đúng thời điểm phiên hết hạn
        close_time = session_data["time"] + close_seconds
        for event_id in skipped_event_id_list:
            add_point(user_data, event_id, -SKIP_PENALTY, close_time)

        del session_dict[session_id]


def apply_logs_to_user(user_data, log_list):
    # Xử lý lần lượt các log của 1 user (đã xếp theo thứ tự thời gian)

    for log_data in log_list:
        log_time = log_data["time"]

        # --- Bước 1: đóng các phiên cũ đã hết hạn trước khi xử lý log này ---
        close_expired_sessions(user_data, log_time)

        # --- Bước 2: log hệ thống ghi lại phiên gợi ý (API gợi ý tự gửi vào hàng đợi) ---
        if log_data["action"] == "IMPRESSION":
            user_data["sessions"][log_data["session_id"]] = {
                "time": log_time,
                "shown": log_data["shown_event_ids"],
                "clicked": [],
            }

        # --- Bước 3: user xem sự kiện -> cộng điểm, đánh dấu đã bấm nếu đến từ phiên gợi ý ---
        elif log_data["action"] == "VIEW":
            point = get_view_point(log_data["dwell_seconds"])
            add_point(user_data, log_data["event_id"], point, log_time)

            session_id = log_data["session_id"]
            if session_id in user_data["sessions"]:
                session_data = user_data["sessions"][session_id]
                if log_data["event_id"] not in session_data["clicked"]:
                    session_data["clicked"].append(log_data["event_id"])


def remove_small_scores(user_data, now_time):
    # Xóa các sự kiện có điểm (đã giảm theo thời gian) gần bằng 0 để file luôn gọn
    score_dict = user_data["scores"]

    # --- Giai đoạn 1: lọc ra các sự kiện có điểm quá nhỏ ---
    small_event_key_list = []
    for event_key in score_dict:
        score_item = score_dict[event_key]
        current_value = decay_value(score_item["value"], score_item["time"], now_time)
        if abs(current_value) < SCORE_REMOVE_BELOW:
            small_event_key_list.append(event_key)

    # --- Giai đoạn 2: xóa ---
    for event_key in small_event_key_list:
        del score_dict[event_key]


def get_user_score_path(user_id):
    return os.path.join(SCORE_FOLDER, "user_" + str(user_id) + ".json")


def load_user_data(user_id):
    # Đọc file điểm của user, chưa có file thì trả về dữ liệu rỗng
    file_path = get_user_score_path(user_id)

    # hàm thư viện os: kiểm tra file có tồn tại không
    if os.path.exists(file_path) == False:
        return {"user_id": user_id, "last_batch_name": "", "scores": {}, "sessions": {}}

    with open(file_path, "r", encoding="utf-8") as file:
        # hàm thư viện json: đọc file JSON thành dict
        return json.load(file)


def save_user_data(user_data):
    # Ghi file .tmp trước rồi đổi tên, để API không bao giờ đọc phải file ghi dở
    file_path = get_user_score_path(user_data["user_id"])
    temp_path = file_path + ".tmp"

    with open(temp_path, "w", encoding="utf-8") as file:
        # hàm thư viện json: ghi dict ra file JSON
        json.dump(user_data, file, ensure_ascii=False)

    # hàm thư viện os: đổi tên file (thay file cũ trong 1 bước)
    os.replace(temp_path, file_path)


def get_current_score_list(user_id, now_time):
    # Trả về danh sách [điểm_hiện_tại, event_id] của user, điểm cao đứng trước
    user_data = load_user_data(user_id)
    score_dict = user_data["scores"]

    score_list = []
    for event_key in score_dict:
        score_item = score_dict[event_key]
        current_value = decay_value(score_item["value"], score_item["time"], now_time)
        score_list.append([current_value, int(event_key)])

    # Sắp xếp giảm dần theo điểm (phần tử đầu của mỗi cặp là điểm)
    score_list.sort(reverse=True)
    return score_list
