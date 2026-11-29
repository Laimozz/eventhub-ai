# Cách tính điểm user thích 1 sự kiện (giải thích: docs/CONG_THUC_DIEM_YEU_THICH.md)
#
#   Xem sự kiện       : + VIEW_SCORE + điểm thưởng theo số giây xem
#   (xem dưới MISCLICK_SECONDS giây chỉ được MISCLICK_SCORE).
#                       Xem lại cùng sự kiện trong VIEW_REPEAT_MINUTES phút:
#                       chỉ tính lần xem có điểm cao nhất (chống F5)
#   Bắt đầu đặt vé    : + CHECKOUT_SCORE
#   Mua vé thành công : + BUY_SCORE, đánh dấu "bought" = True và lưu ngày mua "bought_time"
#   Bỏ qua gợi ý      : - SKIP_MINUS_SCORE / log2(vị trí card + 1)
#   (card càng ở dưới càng bị trừ ít, giống hệ số của NDCG)
#   Giảm theo ngày    : điểm bây giờ = điểm cũ * 0.5 ^ (số ngày đã qua / DAYS_TO_HALF_SCORE)
#
# Mỗi sự kiện lưu: value (điểm), time (lúc lưu điểm đó),
# và vài thông tin phụ (đã mua chưa, lần xem gần nhất).
# Khi có điểm mới: value = điểm cũ (đã giảm tới bây giờ) + điểm mới, time = bây giờ.

# thư viện chuẩn Python: os - làm việc với file và đường dẫn
import os

# thư viện chuẩn Python: json - đọc/ghi file điểm dạng JSON
import json

# thư viện chuẩn Python: time - chờ 1 chút rồi thử lại khi file đang bị chương trình khác mở
import time

# thư viện chuẩn Python: math - hàm log2 để trừ điểm ít dần theo vị trí card
import math

# từ file: config.py - các con số để tính điểm và thư mục score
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
    SCORE_REMOVE_BELOW,
    SCORE_FOLDER,
)

SECONDS_PER_DAY = 86400

# Đổi tên file điểm bị lỗi (Windows: file đang bị mở) thì thử lại bấy nhiêu lần,
# mỗi lần cách nhau bấy nhiêu giây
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

    if event_key in score_dict:
        old_item = score_dict[event_key]
        old_score = reduce_score_by_time(old_item["value"], old_item["time"], now_time)
        # Chép lại các thông tin phụ của lần trước (đã mua chưa, ngày mua, lần xem gần nhất)
        new_item = dict(old_item)
    else:
        old_score = 0.0
        new_item = {"bought": False}

    new_item["value"] = old_score + score
    new_item["time"] = now_time
    score_dict[event_key] = new_item
    return new_item


def get_view_score_to_add(user_data, event_id, view_seconds, now_time):
    # Chống F5: xem lại cùng 1 sự kiện trong VIEW_REPEAT_MINUTES
    # phút thì chỉ tính lần xem có điểm cao nhất.
    # Ví dụ: lần 1 xem 5 giây (1.08 điểm), lần 2 xem 120 giây
    # (3 điểm) -> lần 2 chỉ cộng thêm 3 - 1.08 = 1.92.
    # Lần 3, 4, 5... không xem lâu hơn thì không cộng gì. Trả về số điểm cần cộng.
    view_score = get_view_score(view_seconds)
    event_key = str(event_id)

    # --- Trường hợp 1: chưa xem bao giờ,
    # hoặc lần xem gần nhất đã quá VIEW_REPEAT_MINUTES phút -> tính như lần đầu ---
    if event_key not in user_data["scores"]:
        return view_score, now_time, view_score
    score_item = user_data["scores"][event_key]
    if "view_window_start" not in score_item:
        return view_score, now_time, view_score
    if now_time - score_item["view_window_start"] >= VIEW_REPEAT_MINUTES * 60:
        return view_score, now_time, view_score

    # --- Trường hợp 2: còn trong khoảng VIEW_REPEAT_MINUTES phút
    # -> chỉ cộng phần điểm cao hơn lần tốt nhất trước đó ---
    best_score = score_item["view_window_best"]
    if view_score <= best_score:
        return 0.0, score_item["view_window_start"], best_score
    return view_score - best_score, score_item["view_window_start"], view_score


def get_view_score(view_seconds):
    # Điểm cho 1 lần xem trang chi tiết sự kiện: xem càng lâu càng nhiều điểm, nhưng có mức tối đa
    if view_seconds < MISCLICK_SECONDS:
        return MISCLICK_SCORE

    used_seconds = view_seconds
    if used_seconds > VIEW_TIME_MAX_SECONDS:
        used_seconds = VIEW_TIME_MAX_SECONDS

    return VIEW_SCORE + VIEW_TIME_SCORE_MAX * used_seconds / VIEW_TIME_MAX_SECONDS


def get_action_score(log_data):
    # Điểm cộng cho 1 hành động của user:
    # VIEW tính theo số giây xem, CHECKOUT và BUY là điểm cố định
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

        # Lọc ra sự kiện được gợi ý (shown) mà không được bấm
        # (clicked), nhớ cả vị trí card (1, 2, 3...)
        skipped_list = []
        for index in range(len(session_data["shown"])):
            event_id = session_data["shown"][index]
            if event_id not in session_data["clicked"]:
                skipped_list.append([event_id, index + 1])

        # Trừ điểm tại đúng lúc phiên hết giờ.
        # Card càng ở dưới thì user càng dễ chưa nhìn tới, nên trừ ít hơn:
        # card 1: -0.30, card 2: -0.19, card 3: -0.15, card 6: -0.11
        # (hệ số 1 / log2(vị trí + 1) giống NDCG)
        close_time = session_data["time"] + close_seconds
        for skipped in skipped_list:
            event_id = skipped[0]
            position = skipped[1]
            minus_score = SKIP_MINUS_SCORE / math.log2(position + 1)
            add_score(user_data, event_id, -minus_score, close_time)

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

        # --- Bước 3: VIEW = user xem sự kiện ---
        # Cộng điểm (có chống F5), nhớ khoảng xem hiện tại
        elif log_data["action"] == "VIEW":
            view_result = get_view_score_to_add(
                user_data, log_data["event_id"], log_data["view_seconds"], log_time
            )
            score_item = add_score(user_data, log_data["event_id"], view_result[0], log_time)
            score_item["view_window_start"] = view_result[1]
            score_item["view_window_best"] = view_result[2]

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


def remove_small_scores(user_data, now_time):
    # Xóa các sự kiện có điểm (đã giảm theo ngày) gần bằng 0 để file luôn gọn.
    # Không xóa sự kiện mới mua trong BUY_MEMORY_DAYS ngày
    # (vẫn cần nhớ để làm gốc gợi ý "liên quan").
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


def is_recently_bought(score_item, now_time):
    # Sự kiện có được mua trong BUY_MEMORY_DAYS ngày gần đây không
    # (file cũ có thể chưa có khóa "bought_time")
    if "bought_time" not in score_item:
        return False
    return now_time - score_item["bought_time"] < BUY_MEMORY_DAYS * SECONDS_PER_DAY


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
    # thì đổi tên bị báo PermissionError.
    # Khi đó chờ 1 chút rồi thử lại, tối đa REPLACE_TRY_COUNT lần.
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
    # Trả về danh sách điểm của user, điểm cao đứng trước. Mỗi dòng:
    #   [điểm bây giờ, event_id, đã mua hay chưa, mới mua trong BUY_MEMORY_DAYS ngày hay không]
    user_data = read_user_file(user_id)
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
