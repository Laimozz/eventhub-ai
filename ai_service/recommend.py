# 3 phần gợi ý (KHÔNG dùng vector user):
#   1. Sự kiện đang quan tâm : sự kiện user có điểm cao nhất, chưa kết thúc
#   2. Sự kiện liên quan     : giống các sự kiện đang quan tâm (thể loại, nhà tổ chức, thành phố, chữ trong tên/mô tả)
#   3. Sự kiện đang hot      : số vé đã bán / số ngày mở bán

# từ file: config.py - các con số cho phần gợi ý
from config import (
    MIN_INTEREST_SCORE, RELATED_BASE_EVENT_COUNT, RELATED_MAX_FROM_DB,
    RELATED_SAME_CATEGORY_SCORE, RELATED_SAME_ORGANIZER_SCORE, RELATED_SAME_CITY_SCORE, RELATED_SAME_WORD_SCORE,
    HOT_MIN_DAYS, HIDE_BOUGHT_EVENTS,
)
# từ file: score.py - lấy danh sách [điểm bây giờ, event_id] của user
from score import get_user_score_list
# từ file: db.py - các câu truy vấn sự kiện
from db import get_not_ended_events_by_ids, get_base_events, find_related_events_in_db, find_hot_events_in_db

# Lấy tối đa bấy nhiêu sự kiện từ file điểm để hỏi DB (tránh câu truy vấn quá dài)
MAX_EVENT_TO_CHECK = 200


def get_interested_events(user_id, top_k, now_time):
    # Phần 1: sự kiện đang quan tâm (điểm >= MIN_INTEREST_SCORE, chưa kết thúc, chưa mua)
    score_list = get_user_score_list(user_id, now_time)

    # --- Giai đoạn 1: lọc ra các sự kiện đủ điểm (score_list đã xếp điểm cao trước) ---
    interested_id_list = []
    score_by_id = {}
    for score_pair in score_list:
        score = score_pair[0]
        event_id = score_pair[1]
        bought = score_pair[2]

        # Sự kiện đã mua thì bỏ qua (user đã có vé), trừ khi tắt HIDE_BOUGHT_EVENTS
        should_hide = False
        if bought == True:
            if HIDE_BOUGHT_EVENTS == True:
                should_hide = True

        if score >= MIN_INTEREST_SCORE and should_hide == False:
            if len(interested_id_list) < MAX_EVENT_TO_CHECK:
                interested_id_list.append(event_id)
                score_by_id[event_id] = score

    # --- Giai đoạn 2: hỏi DB, chỉ giữ sự kiện chưa kết thúc, lấy top_k sự kiện đầu ---
    not_ended_event_list = get_not_ended_events_by_ids(interested_id_list)

    result_list = []
    for event_data in not_ended_event_list:
        if len(result_list) < top_k:
            event_data["interestScore"] = round(score_by_id[event_data["id"]], 4)
            result_list.append(event_data)
    return result_list


def make_search_words(event_name):
    # Tách tên sự kiện thành các từ, nối bằng " or " để PostgreSQL tìm sự kiện có ÍT NHẤT 1 từ giống
    # Ví dụ: "Đêm nhạc Rock 2026" -> "đêm or nhạc or rock or 2026"
    raw_word_list = event_name.lower().split()

    # --- Giai đoạn 1: bỏ ký tự đặc biệt trong từng từ, chỉ giữ từ có từ 2 ký tự trở lên ---
    clean_word_list = []
    for raw_word in raw_word_list:
        clean_word = ""
        for character in raw_word:
            if character.isalnum():
                clean_word = clean_word + character
        if len(clean_word) >= 2:
            if clean_word not in clean_word_list:
                clean_word_list.append(clean_word)

    # --- Giai đoạn 2: nối lại ---
    return " or ".join(clean_word_list)


def get_related_events(user_id, top_k, now_time):
    # Phần 2: sự kiện liên quan tới các sự kiện đang quan tâm (chưa kết thúc)
    score_list = get_user_score_list(user_id, now_time)

    # --- Bước 1: chọn sự kiện gốc và danh sách cần bỏ ra ---
    # Sự kiện gốc gồm 2 loại (có thể đã kết thúc, vẫn cho biết user thích gì):
    #   - RELATED_BASE_EVENT_COUNT sự kiện điểm cao nhất: trọng số = điểm / điểm cao nhất (cao nhất được 1)
    #   - tối đa RELATED_BASE_EVENT_COUNT sự kiện mua trong BUY_MEMORY_DAYS ngày: trọng số 1, dù điểm đã giảm thấp
    # Bỏ ra: sự kiện đã nằm trong phần "đang quan tâm", sự kiện đã mua, sự kiện bị điểm âm (user hay bỏ qua)
    base_weight_by_id = {}
    bought_base_count = 0
    score_base_count = 0
    skip_id_list = []
    highest_score = score_list[0][0]   # score_list đã xếp điểm cao trước
    for score_pair in score_list:
        score = score_pair[0]
        event_id = score_pair[1]
        bought = score_pair[2]
        recently_bought = score_pair[3]

        # Chọn sự kiện gốc: ưu tiên sự kiện mới mua, sau đó tới sự kiện điểm cao
        if recently_bought == True and bought_base_count < RELATED_BASE_EVENT_COUNT:
            base_weight_by_id[event_id] = 1.0
            bought_base_count = bought_base_count + 1
        elif score >= MIN_INTEREST_SCORE and score_base_count < RELATED_BASE_EVENT_COUNT:
            base_weight_by_id[event_id] = score / highest_score
            score_base_count = score_base_count + 1

        # Danh sách bỏ ra
        if score >= MIN_INTEREST_SCORE or score < 0 or bought == True:
            skip_id_list.append(event_id)

    if len(base_weight_by_id) == 0:
        return []

    # --- Bước 2: với mỗi sự kiện gốc, lấy sự kiện giống nó từ DB, cộng dồn điểm (nhân trọng số) ---
    score_dict = {
        "category": RELATED_SAME_CATEGORY_SCORE,
        "organizer": RELATED_SAME_ORGANIZER_SCORE,
        "city": RELATED_SAME_CITY_SCORE,
        "word": RELATED_SAME_WORD_SCORE,
    }
    total_score_by_id = {}
    base_event_list = get_base_events(list(base_weight_by_id.keys()))
    for base_event in base_event_list:
        base_weight = base_weight_by_id[base_event["id"]]
        search_words = make_search_words(base_event["name"])
        related_row_list = find_related_events_in_db(base_event, search_words, score_dict, RELATED_MAX_FROM_DB)

        for related_row in related_row_list:
            if related_row["id"] not in skip_id_list:
                old_total = total_score_by_id.get(related_row["id"], 0.0)
                total_score_by_id[related_row["id"]] = old_total + base_weight * float(related_row["related_score"])

    # --- Bước 3: xếp điểm giảm dần, lấy thông tin để hiển thị ---
    total_pair_list = []
    for event_id in total_score_by_id:
        total_pair_list.append([total_score_by_id[event_id], event_id])
    total_pair_list.sort(reverse=True)

    top_id_list = []
    for total_pair in total_pair_list:
        if len(top_id_list) < top_k:
            top_id_list.append(total_pair[1])

    result_list = get_not_ended_events_by_ids(top_id_list)
    for event_data in result_list:
        event_data["relatedScore"] = round(total_score_by_id[event_data["id"]], 4)
    return result_list


def get_hot_events(user_id, top_k, now_time):
    # Phần 3: sự kiện đang hot = số vé đã bán / số ngày mở bán (chưa kết thúc)
    # Nếu user đã đăng nhập thì bỏ các sự kiện user hay bỏ qua (điểm âm) và sự kiện user đã mua

    # --- Bước 1: lọc ra sự kiện bị điểm âm hoặc đã mua của user ---
    skip_id_list = []
    if user_id > 0:
        score_list = get_user_score_list(user_id, now_time)
        for score_pair in score_list:
            score = score_pair[0]
            event_id = score_pair[1]
            bought = score_pair[2]
            if score < 0:
                skip_id_list.append(event_id)
            elif bought == True and HIDE_BOUGHT_EVENTS == True:
                skip_id_list.append(event_id)

    # --- Bước 2: lấy top sự kiện hot từ DB ---
    hot_row_list = find_hot_events_in_db(skip_id_list, HOT_MIN_DAYS, top_k)

    hot_id_list = []
    hot_row_by_id = {}
    for hot_row in hot_row_list:
        hot_id_list.append(hot_row["id"])
        hot_row_by_id[hot_row["id"]] = hot_row

    # --- Bước 3: lấy thông tin để hiển thị, kèm số vé đã bán và điểm hot ---
    result_list = get_not_ended_events_by_ids(hot_id_list)
    for event_data in result_list:
        hot_row = hot_row_by_id[event_data["id"]]
        event_data["soldTicketCount"] = int(hot_row["sold_ticket_count"])
        event_data["hotScore"] = round(float(hot_row["hot_score"]), 4)
    return result_list
