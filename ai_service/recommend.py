# 3 thành phần gợi ý (KHÔNG dùng vector user):
#   1. Sự kiện đang quan tâm  : sự kiện có điểm yêu thích cao nhất, chưa kết thúc
#   2. Sự kiện liên quan      : giống các sự kiện đang quan tâm (thể loại, nhà tổ chức, thành phố, chữ trong tên/mô tả)
#   3. Sự kiện đang hot       : số vé đã bán / số ngày mở bán

# từ file: config.py - các con số cấu hình cho phần gợi ý
from config import (
    MIN_INTEREST_SCORE, RELATED_SEED_COUNT, RELATED_CANDIDATE_LIMIT,
    RELATED_CATEGORY_POINT, RELATED_ORGANIZER_POINT, RELATED_CITY_POINT, RELATED_TEXT_POINT,
    HOT_MIN_DAYS,
)
# từ file: score.py - lấy danh sách [điểm hiện tại, event_id] của user
from score import get_current_score_list
# từ file: db.py - các câu truy vấn sự kiện
from db import (
    fetch_active_event_list_by_ids, fetch_seed_event_list, fetch_related_candidate_list, fetch_hot_event_list,
)

# Đọc tối đa bấy nhiêu sự kiện quan tâm từ file điểm để hỏi DB (tránh câu truy vấn quá dài)
MAX_INTEREST_ID_TO_CHECK = 200


def get_interest_event_list(user_id, top_k, now_time):
    # Thành phần 1: sự kiện đang quan tâm (điểm >= MIN_INTEREST_SCORE và chưa kết thúc)
    score_list = get_current_score_list(user_id, now_time)

    # --- Giai đoạn 1: lọc ra các sự kiện đủ điểm quan tâm (score_list đã xếp điểm cao trước) ---
    interest_id_list = []
    score_by_id = {}
    for score_pair in score_list:
        score_value = score_pair[0]
        event_id = score_pair[1]
        if score_value >= MIN_INTEREST_SCORE:
            if len(interest_id_list) < MAX_INTEREST_ID_TO_CHECK:
                interest_id_list.append(event_id)
                score_by_id[event_id] = score_value

    # --- Giai đoạn 2: hỏi DB, chỉ giữ sự kiện chưa kết thúc, cắt lấy top_k ---
    active_event_list = fetch_active_event_list_by_ids(interest_id_list)

    result_list = []
    for event_data in active_event_list:
        if len(result_list) < top_k:
            event_data["interestScore"] = round(score_by_id[event_data["id"]], 4)
            result_list.append(event_data)
    return result_list


def make_text_query(event_name):
    # Tách tên sự kiện thành các từ, nối bằng " or " để PostgreSQL tìm sự kiện có ÍT NHẤT 1 từ giống
    # Ví dụ: "Đêm nhạc Rock 2026" -> "đêm or nhạc or rock or 2026"
    raw_word_list = event_name.lower().split()

    # --- Giai đoạn 1: bỏ ký tự đặc biệt trong từng từ, lọc ra từ có từ 2 ký tự trở lên ---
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


def get_related_event_list(user_id, top_k, now_time):
    # Thành phần 2: sự kiện liên quan tới các sự kiện đang quan tâm (chưa kết thúc)
    score_list = get_current_score_list(user_id, now_time)

    # --- Bước 1: chọn sự kiện gốc và danh sách cần loại ra ---
    # Sự kiện gốc: RELATED_SEED_COUNT sự kiện điểm cao nhất (có thể đã kết thúc, vẫn cho biết sở thích của user)
    # Loại ra: sự kiện đã nằm trong nhóm "đang quan tâm" và sự kiện bị điểm âm (user hay bỏ qua)
    seed_weight_by_id = {}
    exclude_id_list = []
    for score_pair in score_list:
        score_value = score_pair[0]
        event_id = score_pair[1]
        if score_value >= MIN_INTEREST_SCORE:
            exclude_id_list.append(event_id)
            if len(seed_weight_by_id) < RELATED_SEED_COUNT:
                seed_weight_by_id[event_id] = score_value
        elif score_value < 0:
            exclude_id_list.append(event_id)

    if len(seed_weight_by_id) == 0:
        return []

    # Đổi điểm gốc về 0..1: sự kiện gốc điểm cao nhất có trọng số 1
    max_seed_score = score_list[0][0]

    # --- Bước 2: với mỗi sự kiện gốc, lấy ứng viên từ DB và cộng dồn điểm liên quan có trọng số ---
    point_dict = {
        "category": RELATED_CATEGORY_POINT,
        "organizer": RELATED_ORGANIZER_POINT,
        "city": RELATED_CITY_POINT,
        "text": RELATED_TEXT_POINT,
    }
    related_total_by_id = {}
    seed_event_list = fetch_seed_event_list(list(seed_weight_by_id.keys()))
    for seed_event in seed_event_list:
        seed_weight = seed_weight_by_id[seed_event["id"]] / max_seed_score
        text_query = make_text_query(seed_event["name"])
        candidate_list = fetch_related_candidate_list(seed_event, text_query, point_dict, RELATED_CANDIDATE_LIMIT)

        for candidate in candidate_list:
            if candidate["id"] not in exclude_id_list:
                old_total = related_total_by_id.get(candidate["id"], 0.0)
                related_total_by_id[candidate["id"]] = old_total + seed_weight * float(candidate["related_point"])

    # --- Bước 3: xếp điểm liên quan giảm dần, lấy thông tin hiển thị ---
    related_pair_list = []
    for event_id in related_total_by_id:
        related_pair_list.append([related_total_by_id[event_id], event_id])
    related_pair_list.sort(reverse=True)

    top_id_list = []
    for related_pair in related_pair_list:
        if len(top_id_list) < top_k:
            top_id_list.append(related_pair[1])

    result_list = fetch_active_event_list_by_ids(top_id_list)
    for event_data in result_list:
        event_data["relatedScore"] = round(related_total_by_id[event_data["id"]], 4)
    return result_list


def get_hot_event_list(user_id, top_k, now_time):
    # Thành phần 3: sự kiện đang hot = số vé đã bán / số ngày mở bán (chưa kết thúc)
    # Nếu là user đã đăng nhập thì bỏ các sự kiện user hay bỏ qua (điểm âm)

    # --- Bước 1: lọc ra sự kiện bị điểm âm của user ---
    exclude_id_list = []
    if user_id > 0:
        score_list = get_current_score_list(user_id, now_time)
        for score_pair in score_list:
            if score_pair[0] < 0:
                exclude_id_list.append(score_pair[1])

    # --- Bước 2: lấy top sự kiện hot từ DB ---
    hot_row_list = fetch_hot_event_list(exclude_id_list, HOT_MIN_DAYS, top_k)

    hot_id_list = []
    hot_row_by_id = {}
    for hot_row in hot_row_list:
        hot_id_list.append(hot_row["id"])
        hot_row_by_id[hot_row["id"]] = hot_row

    # --- Bước 3: lấy thông tin hiển thị, kèm số vé đã bán và điểm hot ---
    result_list = fetch_active_event_list_by_ids(hot_id_list)
    for event_data in result_list:
        hot_row = hot_row_by_id[event_data["id"]]
        event_data["soldTicketCount"] = int(hot_row["sold_ticket_count"])
        event_data["hotScore"] = round(float(hot_row["hot_score"]), 4)
    return result_list
