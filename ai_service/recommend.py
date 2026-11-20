# 3 phần gợi ý (KHÔNG dùng vector user) và tìm kiếm bằng chữ:
#   1. Sự kiện đang quan tâm : sự kiện user có điểm cao nhất, chưa kết thúc
#   2. Sự kiện liên quan     : sự kiện có VECTOR (embedding) giống nhất với các sự kiện đang quan tâm / vừa mua
#   3. Sự kiện đang hot      : số vé đã bán / số ngày mở bán
#   Tìm kiếm (/search)       : lai giữa vector và từ khóa, gộp bằng RRF

# từ file: config.py - các con số cho phần gợi ý và tìm kiếm
from config import (
    MIN_INTEREST_SCORE, RELATED_BASE_EVENT_COUNT, RELATED_CANDIDATE_COUNT, HOT_MIN_DAYS, HIDE_BOUGHT_EVENTS,
    SEARCH_CANDIDATE_COUNT, SEARCH_RRF_K, SEARCH_VECTOR_WEIGHT, SEARCH_KEYWORD_WEIGHT,
)
# từ file: score.py - lấy danh sách [điểm bây giờ, event_id, đã mua, mới mua] của user
from score import get_user_score_list
# từ file: db.py - các câu truy vấn sự kiện
from db import get_not_ended_events_by_ids, find_hot_events_in_db, search_events_by_keyword, get_not_ended_event_ids
# từ file: vector_store.py - lấy vector (đã trừ trung bình) của 1 sự kiện, tìm sự kiện giống nhất (tìm kiếm / liên quan)
from vector_store import get_centered_vector, find_similar, find_similar_events
# từ file: embedding.py - mã hóa câu tìm kiếm thành vector
from embedding import encode_query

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

    # --- Bước 2: với mỗi sự kiện gốc, so vector của nó với vector của mọi sự kiện khác ---
    # Điểm liên quan = trung bình có trọng số của độ giống cosine với các sự kiện gốc (từ -1 đến 1, càng lớn càng giống).
    # Dùng vector đã trừ trung bình (mean-centering, xem vector_store.py) để phần chung của mọi sự kiện không lấn át.
    # Hoàn toàn dựa vào embedding, KHÔNG có luật cộng điểm theo thể loại / nhà tổ chức / thành phố.
    total_score_by_id = {}
    total_weight = 0.0
    for base_id in base_weight_by_id:
        base_vector = get_centered_vector(base_id)
        # Sự kiện gốc chưa có vector (vừa tạo, thread chưa kịp mã hóa) thì bỏ qua
        if base_vector is not None:
            base_weight = base_weight_by_id[base_id]
            total_weight = total_weight + base_weight
            for similar_pair in find_similar_events(base_vector, RELATED_CANDIDATE_COUNT):
                similarity = similar_pair[0]
                event_id = similar_pair[1]
                if event_id not in skip_id_list and event_id not in base_weight_by_id:
                    old_total = total_score_by_id.get(event_id, 0.0)
                    total_score_by_id[event_id] = old_total + base_weight * similarity

    if total_weight == 0:
        return []

    # --- Bước 3: xếp điểm giảm dần, chỉ giữ sự kiện chưa kết thúc, lấy thông tin để hiển thị ---
    total_pair_list = []
    for event_id in total_score_by_id:
        total_pair_list.append([total_score_by_id[event_id] / total_weight, event_id])
    total_pair_list.sort(reverse=True)

    candidate_id_list = []
    for total_pair in total_pair_list:
        candidate_id_list.append(total_pair[1])
    not_ended_id_list = get_not_ended_event_ids(candidate_id_list)

    top_id_list = []
    for total_pair in total_pair_list:
        if total_pair[1] in not_ended_id_list and len(top_id_list) < top_k:
            top_id_list.append(total_pair[1])

    result_list = get_not_ended_events_by_ids(top_id_list)
    for event_data in result_list:
        event_data["relatedScore"] = round(total_score_by_id[event_data["id"]] / total_weight, 4)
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


def rank_by_vector(query_text, limit):
    # Xếp hạng sự kiện theo độ giống nghĩa giữa câu tìm kiếm và nội dung sự kiện. Trả về list event_id
    query_vector = encode_query(query_text)
    id_list = []
    for similar_pair in find_similar(query_vector, limit):
        id_list.append(similar_pair[1])
    return id_list


def rank_by_keyword(query_text, limit, only_not_ended):
    # Xếp hạng sự kiện theo chữ khớp (full-text search của PostgreSQL). Trả về list event_id
    id_list = []
    for row in search_events_by_keyword(query_text, limit, only_not_ended):
        id_list.append(row["id"])
    return id_list


def merge_by_rrf(ranked_list_list, weight_list):
    # Gộp nhiều bảng xếp hạng bằng RRF (Reciprocal Rank Fusion) có trọng số:
    #   điểm RRF(sự kiện) = tổng của trọng_số_bảng / (SEARCH_RRF_K + thứ hạng của sự kiện trong từng bảng)
    # Chỉ dùng thứ hạng, không dùng điểm gốc, nên không cần chỉnh trọng số giữa 2 cách (điểm cosine và điểm từ khóa
    # khác thang đo). Đây là cách gộp mặc định của hybrid search trong Elasticsearch, OpenSearch, Azure AI Search.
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


def search_events(query_text, top_k, only_not_ended):
    # Tìm sự kiện bằng chữ: lai vector (hiểu nghĩa: "nhạc sống cuối tuần" ra "live concert")
    # và từ khóa (khớp đúng tên riêng: "Đen Vâu", "Marathon"), gộp bằng RRF.
    # Trả về list [điểm RRF, event_id, hạng theo vector, hạng theo từ khóa] (hạng = 0 nghĩa là không có trong bảng đó)

    # --- Bước 1: xếp hạng theo từng cách ---
    vector_id_list = rank_by_vector(query_text, SEARCH_CANDIDATE_COUNT)
    if only_not_ended == True:
        # Lọc sự kiện đã kết thúc khỏi bảng vector trước khi gộp, để thứ hạng 2 bảng tính trên cùng tập sự kiện
        not_ended_id_list = get_not_ended_event_ids(vector_id_list)
        filtered_id_list = []
        for event_id in vector_id_list:
            if event_id in not_ended_id_list:
                filtered_id_list.append(event_id)
        vector_id_list = filtered_id_list
    keyword_id_list = rank_by_keyword(query_text, SEARCH_CANDIDATE_COUNT, only_not_ended)

    # --- Bước 2: gộp bằng RRF, lấy top_k ---
    result_list = []
    for pair in merge_by_rrf([vector_id_list, keyword_id_list], [SEARCH_VECTOR_WEIGHT, SEARCH_KEYWORD_WEIGHT]):
        if len(result_list) < top_k:
            event_id = pair[1]
            vector_rank = 0
            if event_id in vector_id_list:
                vector_rank = vector_id_list.index(event_id) + 1
            keyword_rank = 0
            if event_id in keyword_id_list:
                keyword_rank = keyword_id_list.index(event_id) + 1
            result_list.append([pair[0], event_id, vector_rank, keyword_rank])
    return result_list


def get_similar_events(event_id, top_k):
    # Sự kiện giống 1 sự kiện cho trước (dùng cho mục "Có thể bạn cũng thích" ở trang chi tiết sự kiện).
    # Chỉ dựa vào vector (đã trừ trung bình), chỉ lấy sự kiện chưa kết thúc. Sự kiện chưa có vector thì trả về list rỗng
    base_vector = get_centered_vector(event_id)
    if base_vector is None:
        return []

    # --- Bước 1: lấy các sự kiện có vector giống nhất (bỏ chính nó) ---
    similarity_by_id = {}
    candidate_id_list = []
    for similar_pair in find_similar_events(base_vector, RELATED_CANDIDATE_COUNT):
        if similar_pair[1] != event_id:
            candidate_id_list.append(similar_pair[1])
            similarity_by_id[similar_pair[1]] = similar_pair[0]

    # --- Bước 2: chỉ giữ sự kiện chưa kết thúc, lấy top_k, kèm độ giống ---
    not_ended_id_list = get_not_ended_event_ids(candidate_id_list)
    top_id_list = []
    for candidate_id in candidate_id_list:
        if candidate_id in not_ended_id_list and len(top_id_list) < top_k:
            top_id_list.append(candidate_id)

    result_list = get_not_ended_events_by_ids(top_id_list)
    for event_data in result_list:
        event_data["similarity"] = round(similarity_by_id[event_data["id"]], 4)
    return result_list
