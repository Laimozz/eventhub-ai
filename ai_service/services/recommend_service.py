# 3 phần gợi ý (KHÔNG dùng vector user) và tìm kiếm bằng chữ:
#   1. Sự kiện đang quan tâm : sự kiện user có điểm cao nhất, chưa kết thúc
#   2. Sự kiện liên quan     : lấy các sự kiện user thích nhất,
#                              rồi tìm sự kiện có VECTOR gần chúng nhất
#   3. Sự kiện đang hot      : số vé đã bán / số ngày mở bán
#   Tìm kiếm bằng chữ        : tìm sự kiện có vector gần câu chữ nhất,
#                              lai thêm từ khóa, gộp bằng RRF
#
# Các hàm dùng chung:
#   get_top_k_favorite_events : top_k sự kiện user thích nhất (đọc file điểm do worker tính)
#   get_event_ids_to_hide     : sự kiện không nên gợi ý cho user (đã mua, hay bỏ qua...)
#   keep_top_not_ended_events : từ danh sách đã xếp hạng, giữ top_k sự kiện chưa kết thúc,
#                               lấy thông tin để hiển thị
#   find_events_near_event    : sự kiện ở gần 1 sự kiện trong không gian vector
#   find_events_near_text     : sự kiện ở gần 1 câu chữ trong không gian vector
#                               (đổi chữ bằng convert_text_to_vector)

# từ file: config.py - các con số cho phần gợi ý và tìm kiếm, tên model tìm kiếm
from config import (
    MIN_INTEREST_SCORE,
    FAVORITE_EVENT_COUNT,
    RELATED_CANDIDATE_COUNT,
    HOT_MIN_DAYS,
    HIDE_BOUGHT_EVENTS,
    SEARCH_CANDIDATE_COUNT,
    SEARCH_RRF_K,
    SEARCH_VECTOR_WEIGHT,
    SEARCH_KEYWORD_WEIGHT,
    SEARCH_MODEL_NAME,
)

# từ file: services/score_service.py - lấy danh sách điểm của user
# (mỗi dòng: [điểm bây giờ, event_id, đã mua, mới mua])
from services.score_service import get_user_score_list

# từ file: repositories/event_repository.py - các câu truy vấn sự kiện
from repositories.event_repository import (
    get_not_ended_events_by_ids,
    find_hot_events_in_db,
    search_events_by_keyword,
    get_not_ended_event_ids,
)

# từ file: ai/vector_store.py - lấy vector của 1 sự kiện, tìm sự kiện có vector gần nhất
from ai.vector_store import get_event_vector, find_nearest_events

# từ file: ai/embedding.py - đổi chữ thành vector
from ai.embedding import convert_text_to_vector

# Lấy tối đa bấy nhiêu sự kiện từ file điểm để hỏi DB (tránh câu truy vấn quá dài)
MAX_EVENT_TO_CHECK = 200


# ================= CÁC HÀM DÙNG CHUNG =================


def find_events_near_event(event_id, top_n):
    # Tìm top_n sự kiện ở gần 1 sự kiện nhất trong không gian vector "related" (bỏ chính nó).
    # Trả về [[độ giống cosine, event_id], ...]. Sự kiện chưa có vector
    # (vừa tạo, chưa kịp tạo vector) thì list rỗng
    event_vector = get_event_vector("related", event_id)
    if event_vector is None:
        return []

    # Lấy thêm 1 vì chính sự kiện đó luôn đứng đầu (giống chính nó nhất)
    result_list = []
    for near_pair in find_nearest_events("related", event_vector, top_n + 1):
        if near_pair[1] != event_id and len(result_list) < top_n:
            result_list.append(near_pair)
    return result_list


def find_events_near_text(text, top_n):
    # Tìm top_n sự kiện ở gần 1 câu chữ nhất trong không gian vector "search".
    # Trả về [[độ giống cosine, event_id], ...]
    text_vector = convert_text_to_vector(text, SEARCH_MODEL_NAME)
    return find_nearest_events("search", text_vector, top_n)


def get_top_k_favorite_events(user_id, top_k, now_time):
    # Lấy top_k sự kiện user thích nhất.
    # Trả về list [{"event_id": ..., "weight": ...}], thích nhất đứng trước.
    # Điểm yêu thích nằm trong file điểm của user
    # (worker tính từ log, xem services/score_service.py), không nằm trong DB.
    # Sự kiện được coi là "thích":
    #   - mới mua trong BUY_MEMORY_DAYS ngày: weight = 1 (dù điểm đã giảm theo thời gian)
    #   - điểm >= MIN_INTEREST_SCORE        : weight = điểm / điểm cao nhất
    #                                         (sự kiện điểm cao nhất được 1)
    # Có thể gồm cả sự kiện đã kết thúc: vẫn cho biết user thích gì
    score_list = get_user_score_list(user_id, now_time)
    if len(score_list) == 0:
        return []
    highest_score = score_list[0][0]  # score_list đã xếp điểm cao trước

    # --- Giai đoạn 1: lọc ra các sự kiện user thích, tính weight ---
    favorite_pair_list = []
    for score_pair in score_list:
        score = score_pair[0]
        event_id = score_pair[1]
        recently_bought = score_pair[3]
        if recently_bought == True:
            favorite_pair_list.append([1.0, event_id])
        elif score >= MIN_INTEREST_SCORE:
            favorite_pair_list.append([score / highest_score, event_id])

    # --- Giai đoạn 2: xếp weight giảm dần, lấy top_k ---
    favorite_pair_list.sort(reverse=True)
    favorite_list = []
    for favorite_pair in favorite_pair_list:
        if len(favorite_list) < top_k:
            favorite_list.append({"event_id": favorite_pair[1], "weight": favorite_pair[0]})
    return favorite_list


def get_event_ids_to_hide(user_id, now_time, hide_interested):
    # Danh sách event_id không nên gợi ý cho user:
    #   - sự kiện bị điểm âm (user hay bỏ qua khi được gợi ý)
    #   - sự kiện đã mua (user đã có vé), trừ khi tắt HIDE_BOUGHT_EVENTS
    #   - nếu hide_interested = True: cả sự kiện đang quan tâm
    #     (đã có trong phần 1, không gợi ý lặp lại)
    hide_id_list = []
    if user_id <= 0:
        return hide_id_list

    for score_pair in get_user_score_list(user_id, now_time):
        score = score_pair[0]
        event_id = score_pair[1]
        bought = score_pair[2]
        if score < 0:
            hide_id_list.append(event_id)
        elif bought == True and HIDE_BOUGHT_EVENTS == True:
            hide_id_list.append(event_id)
        elif score >= MIN_INTEREST_SCORE and hide_interested == True:
            hide_id_list.append(event_id)
    return hide_id_list


def keep_top_not_ended_events(ranked_pair_list, top_k, score_name):
    # ranked_pair_list: [[điểm, event_id], ...] đã xếp điểm cao trước.
    # Giữ top_k sự kiện chưa kết thúc, lấy thông tin để hiển thị, kèm điểm vào trường score_name
    score_by_id = {}
    candidate_id_list = []
    for ranked_pair in ranked_pair_list:
        candidate_id_list.append(ranked_pair[1])
        score_by_id[ranked_pair[1]] = ranked_pair[0]

    # --- Giai đoạn 1: hỏi DB sự kiện nào chưa kết thúc, lấy top_k theo đúng thứ hạng ---
    not_ended_id_list = get_not_ended_event_ids(candidate_id_list)
    top_id_list = []
    for event_id in candidate_id_list:
        if event_id in not_ended_id_list and len(top_id_list) < top_k:
            top_id_list.append(event_id)

    # --- Giai đoạn 2: lấy thông tin hiển thị, kèm điểm ---
    result_list = get_not_ended_events_by_ids(top_id_list)
    for event_data in result_list:
        event_data[score_name] = round(score_by_id[event_data["id"]], 5)
    return result_list


# ================= 3 PHẦN GỢI Ý =================


def get_interested_events(user_id, top_k, now_time):
    # Phần 1: sự kiện đang quan tâm (điểm >= MIN_INTEREST_SCORE, chưa kết thúc, chưa mua)
    score_list = get_user_score_list(user_id, now_time)

    # --- Giai đoạn 1: lọc ra các sự kiện đủ điểm (score_list đã xếp điểm cao trước) ---
    interested_pair_list = []
    for score_pair in score_list:
        score = score_pair[0]
        event_id = score_pair[1]
        bought = score_pair[2]

        # Sự kiện đã mua thì bỏ qua (user đã có vé), trừ khi tắt HIDE_BOUGHT_EVENTS
        should_hide = False
        if bought == True and HIDE_BOUGHT_EVENTS == True:
            should_hide = True

        if (
            score >= MIN_INTEREST_SCORE
            and should_hide == False
            and len(interested_pair_list) < MAX_EVENT_TO_CHECK
        ):
            interested_pair_list.append([score, event_id])

    # --- Giai đoạn 2: chỉ giữ sự kiện chưa kết thúc, lấy top_k ---
    return keep_top_not_ended_events(interested_pair_list, top_k, "interestScore")


def get_related_events(user_id, top_k, now_time):
    # Phần 2: sự kiện liên quan tới các sự kiện user thích nhất
    # (chưa kết thúc). Hoàn toàn dựa vào embedding,
    # KHÔNG có luật cộng điểm theo thể loại / nhà tổ chức / thành phố.

    # --- Bước 1: lấy các sự kiện user thích nhất ---
    favorite_list = get_top_k_favorite_events(user_id, FAVORITE_EVENT_COUNT, now_time)
    if len(favorite_list) == 0:
        return []

    # --- Bước 2: danh sách bỏ ra: sự kiện đã mua, điểm âm,
    # đã có trong phần "đang quan tâm", và chính các sự kiện gốc ---
    hide_id_list = get_event_ids_to_hide(user_id, now_time, True)
    for favorite in favorite_list:
        hide_id_list.append(favorite["event_id"])

    # --- Bước 3: với mỗi sự kiện user thích, tìm các sự kiện ở gần nó trong không gian vector ---
    # Điểm liên quan = trung bình có trọng số
    # (weight) của độ giống cosine với các sự kiện user thích
    total_score_by_id = {}
    total_weight = 0.0
    for favorite in favorite_list:
        near_list = find_events_near_event(favorite["event_id"], RELATED_CANDIDATE_COUNT)
        # Sự kiện chưa có vector thì near_list rỗng, không tính weight của nó
        if len(near_list) > 0:
            total_weight = total_weight + favorite["weight"]
        for near_pair in near_list:
            similarity = near_pair[0]
            event_id = near_pair[1]
            if event_id not in hide_id_list:
                old_total = total_score_by_id.get(event_id, 0.0)
                total_score_by_id[event_id] = old_total + favorite["weight"] * similarity

    if total_weight == 0:
        return []

    # --- Bước 4: xếp điểm giảm dần, giữ top_k sự kiện chưa kết thúc ---
    related_pair_list = []
    for event_id in total_score_by_id:
        related_pair_list.append([total_score_by_id[event_id] / total_weight, event_id])
    related_pair_list.sort(reverse=True)
    return keep_top_not_ended_events(related_pair_list, top_k, "relatedScore")


def get_hot_events(user_id, top_k, now_time):
    # Phần 3: sự kiện đang hot = số vé đã bán / số ngày mở bán (chưa kết thúc)
    # Nếu user đã đăng nhập thì bỏ các sự kiện user hay bỏ qua (điểm âm) và sự kiện user đã mua

    # --- Bước 1: lấy top sự kiện hot từ DB (đã bỏ sự kiện không nên gợi ý cho user) ---
    hide_id_list = get_event_ids_to_hide(user_id, now_time, False)
    hot_row_list = find_hot_events_in_db(hide_id_list, HOT_MIN_DAYS, top_k)

    hot_pair_list = []
    hot_row_by_id = {}
    for hot_row in hot_row_list:
        hot_pair_list.append([float(hot_row["hot_score"]), hot_row["id"]])
        hot_row_by_id[hot_row["id"]] = hot_row

    # --- Bước 2: lấy thông tin để hiển thị, kèm điểm hot và số vé đã bán ---
    result_list = keep_top_not_ended_events(hot_pair_list, top_k, "hotScore")
    for event_data in result_list:
        event_data["soldTicketCount"] = int(hot_row_by_id[event_data["id"]]["sold_ticket_count"])
    return result_list


def get_similar_events(event_id, top_k):
    # Sự kiện giống 1 sự kiện cho trước (mục "Có thể bạn cũng thích" ở trang chi tiết sự kiện).
    # Chỉ dựa vào vector: tìm các sự kiện ở gần nó trong không gian vector,
    # giữ top_k sự kiện chưa kết thúc
    near_list = find_events_near_event(event_id, RELATED_CANDIDATE_COUNT)
    return keep_top_not_ended_events(near_list, top_k, "similarity")


# ================= TÌM KIẾM BẰNG CHỮ =================


def get_event_ids_by_vector(text, limit):
    # Xếp hạng sự kiện theo độ gần trong không gian vector giữa câu chữ và nội dung sự kiện.
    # Trả về list event_id
    id_list = []
    for near_pair in find_events_near_text(text, limit):
        id_list.append(near_pair[1])
    return id_list


def get_event_ids_by_keyword(text, limit, only_not_ended):
    # Xếp hạng sự kiện theo chữ khớp (full-text search của PostgreSQL). Trả về list event_id
    id_list = []
    for row in search_events_by_keyword(text, limit, only_not_ended):
        id_list.append(row["id"])
    return id_list


def merge_by_rrf(ranked_list_list, weight_list):
    # Gộp nhiều bảng xếp hạng bằng RRF (Reciprocal Rank Fusion) có trọng số:
    #   điểm RRF(sự kiện) = tổng của: trọng_số_bảng / (SEARCH_RRF_K + thứ hạng trong bảng đó)
    # Chỉ dùng thứ hạng, không dùng điểm gốc, nên không phải quy đổi giữa 2 thang đo
    # (điểm cosine và điểm từ khóa khác thang đo).
    # Đây là cách gộp mặc định của hybrid search trong Elasticsearch, OpenSearch, Azure AI Search.
    # Trả về [[điểm RRF, event_id], ...] điểm cao đứng trước
    rrf_score_by_id = {}
    for list_number in range(len(ranked_list_list)):
        ranked_list = ranked_list_list[list_number]
        weight = weight_list[list_number]
        for index in range(len(ranked_list)):
            event_id = ranked_list[index]
            rank = index + 1
            old_score = rrf_score_by_id.get(event_id, 0.0)
            rrf_score_by_id[event_id] = old_score + weight / (SEARCH_RRF_K + rank)

    pair_list = []
    for event_id in rrf_score_by_id:
        pair_list.append([rrf_score_by_id[event_id], event_id])
    pair_list.sort(reverse=True)
    return pair_list


def get_events_by_text(text, top_k):
    # Tìm sự kiện CHƯA KẾT THÚC bằng chữ người dùng gõ:
    #   - vector (hiểu nghĩa: "nhạc sống cuối tuần" ra "live concert"), trọng số
    #     SEARCH_VECTOR_WEIGHT
    #   - từ khóa (khớp đúng tên riêng: "Đen Vâu", "Marathon"), trọng số SEARCH_KEYWORD_WEIGHT
    # rồi gộp bằng RRF. Mỗi sự kiện kèm điểm RRF (searchScore),
    # hạng theo vector, hạng theo từ khóa (0 = không có)

    # --- Bước 1: xếp hạng theo từng cách ---
    # Lọc sự kiện đã kết thúc khỏi bảng vector trước khi gộp,
    # để thứ hạng 2 bảng tính trên cùng tập sự kiện
    all_vector_id_list = get_event_ids_by_vector(text, SEARCH_CANDIDATE_COUNT)
    not_ended_id_list = get_not_ended_event_ids(all_vector_id_list)
    vector_id_list = []
    for event_id in all_vector_id_list:
        if event_id in not_ended_id_list:
            vector_id_list.append(event_id)
    keyword_id_list = get_event_ids_by_keyword(text, SEARCH_CANDIDATE_COUNT, True)

    # --- Bước 2: gộp bằng RRF, giữ top_k sự kiện chưa kết thúc ---
    merged_pair_list = merge_by_rrf(
        [vector_id_list, keyword_id_list], [SEARCH_VECTOR_WEIGHT, SEARCH_KEYWORD_WEIGHT]
    )
    result_list = keep_top_not_ended_events(merged_pair_list, top_k, "searchScore")

    # --- Bước 3: kèm hạng theo từng cách để dễ kiểm tra ---
    for event_data in result_list:
        event_data["vectorRank"] = 0
        if event_data["id"] in vector_id_list:
            event_data["vectorRank"] = vector_id_list.index(event_data["id"]) + 1
        event_data["keywordRank"] = 0
        if event_data["id"] in keyword_id_list:
            event_data["keywordRank"] = keyword_id_list.index(event_data["id"]) + 1
    return result_list
