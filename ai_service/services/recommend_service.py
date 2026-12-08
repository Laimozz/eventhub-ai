# Gợi ý và tìm kiếm sự kiện:
#   get_feed_page       : mục "Gợi ý cho bạn" ở trang chủ (GET /recommend/feed), mỗi part 12 sự kiện:
#                         part 0 = 6 sự kiện user thích nhất + 6 sự kiện giống,
#                         part sau lấy từ bộ nhớ tạm (luôn chuẩn bị sẵn 3 part)
#   get_similar_events  : sự kiện giống 1 sự kiện (trang chi tiết, GET /recommend/similar/{id})
#   get_events_by_text  : tìm kiếm bằng chữ (GET /search)

# từ file: config.py - các con số cho phần gợi ý và tìm kiếm, tên model tìm kiếm
from config import (
    MIN_INTEREST_SCORE,
    SEARCH_MODEL_NAME,
    RELATED_MODEL_NAME,
    SEARCH_USE_GEMINI,
    HIDE_BELOW_SCORE,
    SESSION_CLOSE_MINUTES,
)

# thư viện: numpy - tính điểm giống với nhiều sự kiện gốc bằng 1 lần nhân ma trận
import numpy

# thư viện chuẩn Python: threading, time, uuid - bộ nhớ tạm các trang gợi ý của từng phiên
import threading
import time
import uuid

# từ file: services/score_service.py - lấy danh sách điểm của user
# (mỗi dòng: [điểm bây giờ, event_id, đã mua, mới mua])
from services.score_service import get_user_score_list

# từ file: repositories/event_repository.py - các câu truy vấn sự kiện
from repositories.event_repository import (
    get_not_ended_events_by_ids,
    find_hot_events_in_db,
    search_events_by_keyword,
    get_not_ended_event_ids,
    remove_accents,
    get_all_event_texts,
    get_upcoming_event_ids,
)

# từ file: ai/vector_store.py - lấy vector của 1 sự kiện, tìm sự kiện có vector gần nhất
from ai.vector_store import get_event_vector, find_nearest_events, get_similarity_to_vectors

# từ file: ai/embedding.py - đổi chữ thành vector
from ai.embedding import convert_text_to_vector, make_event_text

# từ file: ai/gemini_embedding.py - xếp hạng sự kiện bằng vector của Gemini (ô tìm kiếm)
from ai import gemini_embedding

# ====== Hằng số chỉ dùng trong file này ======
# Sự kiện đã mua thì không gợi ý lại (user đã có vé rồi),
# nhưng vẫn dùng làm sự kiện gốc để tìm sự kiện giống. Muốn vẫn hiện thì đổi thành False
HIDE_BOUGHT_EVENTS = True
# lấy 100 sự kiện giống nhất theo vector, rồi mới hỏi DB xem cái nào chưa kết thúc
RELATED_CANDIDATE_COUNT = 100
# Mục "Gợi ý cho bạn" (GET /recommend/feed), mỗi part (1 lần hiện) FEED_PAGE_SIZE = 12 sự kiện:
#   - Part 0: FEED_FAVORITE_PER_PAGE = 6 sự kiện điểm cao nhất (get_favorite_event_by_logs)
#     + 6 sự kiện giống 6 sự kiện đó (get_similar_event_by_other_event, 6 sự kiện đó làm gốc
#     cho cả phiên). Đồng thời chuẩn bị sẵn PREPARE_EVENT_FOR_NEXT_PART part tiếp theo
#     (3 x 12 = 36 sự kiện) trong bộ nhớ tạm.
#   - Bấm "Xem thêm" (part_of_sections = 1, 2, ...): lấy 12 sự kiện trong bộ nhớ tạm. Bộ nhớ tạm
#     còn dưới 12 thì nạp thêm 36 sự kiện tiếp theo (giống gốc ít hơn, bỏ các sự kiện đã lấy).
#   - Hết sự kiện giống thì lấy sự kiện hot, rồi sự kiện sắp diễn ra.
FEED_PAGE_SIZE = 12
FEED_FAVORITE_PER_PAGE = 6
PREPARE_EVENT_FOR_NEXT_PART = 3
FEED_MAX_PARTS = 20  # tối đa 20 part (240 sự kiện) cho 1 phiên, giới hạn bộ nhớ tạm
# Lai 2 cách rồi gộp bằng RRF (Reciprocal Rank Fusion),
# giống hybrid search của Elasticsearch, Azure AI Search:
#   điểm RRF = tổng của 1 / (SEARCH_RRF_K + thứ hạng trong từng danh sách)
SEARCH_CANDIDATE_COUNT = 50  # mỗi cách (vector, từ khóa) lấy bấy nhiêu kết quả trước khi gộp
# hằng số k của RRF, 60 là giá trị mặc định trong bài báo gốc và trong Elasticsearch
SEARCH_RRF_K = 60
# Trọng số của từng bảng khi gộp (RRF có trọng số, Elasticsearch và Azure AI Search đều hỗ trợ).
# Vector là chính, từ khóa là phụ: full-text của PostgreSQL tách tiếng Việt theo âm tiết
# ("ứng dụng" -> "ứng", "dụng"), nên hay khớp nhầm.
# Đo trên e2e_test/embedding_models/ (e5-small):
# chỉ vector MRR 0.976, RRF 1:1 còn 0.945, RRF 3:1 là 0.964.
# Từ khóa vẫn giúp bắt đúng tên riêng và tìm ra ngay sự kiện vừa tạo khi vector chưa kịp mã hóa.
SEARCH_VECTOR_WEIGHT = 3.0
SEARCH_KEYWORD_WEIGHT = 1.0
# Cổng lọc liên quan: bỏ sự kiện không liên quan thay vì luôn trả đủ top_k.
# Điểm của e5-small dồn sát nhau (câu "sửa xe máy" được 0.83, cao hơn "live music concert" 0.80)
# nên không đặt ngưỡng trên e5 được. Model RELATED_MODEL_NAME (MiniLM) tách rõ hơn:
# câu liên quan, sự kiện đứng đầu được 0.35 - 0.75; câu không liên quan ("sửa xe máy",
# "mua bảo hiểm ô tô", "asdfgh") chỉ 0.11 - 0.23. Trên 42 câu của e2e_test/embedding_models,
# sự kiện đúng thấp nhất được 0.285 ("bán hàng online livestream" -> hội thảo thương mại điện tử).
# -> vẫn xếp hạng bằng e5, chỉ giữ sự kiện có độ giống MiniLM >= ngưỡng này,
#    hoặc khớp mạnh theo từ khóa (xem SEARCH_MIN_WORD_COVERAGE).
SEARCH_MIN_RELATED_SIMILARITY = 0.27
# Khớp mạnh = khớp ít nhất bấy nhiêu phần số từ của câu tìm (không phân biệt dấu): "su kien am nhac"
# khớp "âm nhạc" là 2/4 = 0.5. Câu gõ không dấu thì chỉ tin các sự kiện khớp mạnh,
# vì cả 2 model vector đều hiểu kém chữ không dấu.
SEARCH_MIN_WORD_COVERAGE = 0.5
# Ngưỡng lọc kết quả, đo ngày 04/12/2026 trên 28 sự kiện chưa kết thúc:
#   câu liên quan: sự kiện đúng được 0.65 - 0.73 ("chạy bộ cuối tuần" -> Marathon 0.67)
#   câu không liên quan: điểm cao nhất chỉ 0.56 - 0.61 ("sua xe may" 0.605, "asdfgh qwerty" 0.561)
# -> giữ sự kiện có điểm >= GEMINI_SEARCH_MIN_SCORE
#    và không kém sự kiện đứng đầu quá GEMINI_SEARCH_MAX_GAP (bỏ đuôi ít liên quan)
GEMINI_SEARCH_MIN_SCORE = 0.63
GEMINI_SEARCH_MAX_GAP = 0.08
# Sự kiện hot = số vé đã bán / số ngày đã mở bán
# (ít nhất HOT_MIN_DAYS ngày, tránh chia cho số quá nhỏ)
HOT_MIN_DAYS = 1.0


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


def get_event_ids_to_hide(user_id, now_time):
    # Danh sách event_id không nên gợi ý cho user:
    #   - sự kiện điểm âm rõ (dưới HIDE_BELOW_SCORE: hay bị lướt qua trong khi user bấm card khác)
    #   - sự kiện đã mua (user đã có vé), trừ khi tắt HIDE_BOUGHT_EVENTS
    hide_id_list = []
    if user_id <= 0:
        return hide_id_list

    for score_pair in get_user_score_list(user_id, now_time):
        score = score_pair[0]
        event_id = score_pair[1]
        bought = score_pair[2]
        if score < HIDE_BELOW_SCORE:
            hide_id_list.append(event_id)
        elif bought == True and HIDE_BOUGHT_EVENTS == True:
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


# ================= SỰ KIỆN GIỐNG 1 SỰ KIỆN (trang chi tiết) =================


def get_similar_events(event_id, top_k):
    # Sự kiện giống 1 sự kiện cho trước (mục "Có thể bạn cũng thích" ở trang chi tiết sự kiện).
    # Chỉ dựa vào vector: tìm các sự kiện ở gần nó trong không gian vector,
    # giữ top_k sự kiện chưa kết thúc
    near_list = find_events_near_event(event_id, RELATED_CANDIDATE_COUNT)
    return keep_top_not_ended_events(near_list, top_k, "similarity")


# ================= GỢI Ý CHO BẠN (nhiều part) =================
#
# 1 phiên = 1 lần mở mục "Gợi ý cho bạn". Mỗi lần hiện (part) 12 sự kiện:
#   part 0 : 6 sự kiện điểm cao nhất + 6 sự kiện giống 6 sự kiện đó (6 sự kiện đó là GỐC của phiên)
#   part 1+: sự kiện giống gốc, giống ít dần (lấy từ bộ nhớ tạm)
# Bộ nhớ tạm của phiên luôn chuẩn bị sẵn PREPARE_EVENT_FOR_NEXT_PART part (36 sự kiện);
# còn dưới 12 thì nạp thêm 36 sự kiện tiếp theo bằng get_similar_event_by_other_event,
# truyền vào danh sách đã lấy để hàm bỏ đi (không cần nhớ "đang ở vị trí thứ mấy").
#
# Bộ nhớ tạm nằm trong RAM của AI service (dict + khóa), chỉ đọc / ghi qua 2 hàm
# get_feed_cache / save_feed_cache. Mỗi phiên chỉ khoảng vài chục số nguyên,
# tự xóa sau SESSION_CLOSE_MINUTES phút không dùng. Khi chạy nhiều process / nhiều máy thì chỉ
# cần sửa 2 hàm này sang Redis (key = session_id, có TTL).

feed_cache = {}
feed_cache_lock = threading.Lock()


def get_feed_cache(session_id, now_time):
    # Dữ liệu tạm của 1 phiên, không có (hoặc đã quá hạn) thì None. Dọn luôn các phiên quá hạn
    with feed_cache_lock:
        for old_session_id in list(feed_cache):
            if now_time - feed_cache[old_session_id]["time"] > SESSION_CLOSE_MINUTES * 60:
                del feed_cache[old_session_id]
        return feed_cache.get(session_id)


def save_feed_cache(session_id, feed_data):
    with feed_cache_lock:
        feed_cache[session_id] = feed_data


def get_favorite_event_by_logs(user_id, now_time=None):
    # Sự kiện user thích nhất, AI server tự lấy từ điểm yêu thích (worker tính từ log hành vi:
    # xem, đặt vé, mua, bấm từ tìm kiếm, bị lướt qua...).
    # Trả về list (thích nhất đứng trước) các dict:
    #   event_id, score (điểm bây giờ), weight (điểm / điểm cao nhất, mới mua = 1),
    #   can_show (được đưa lên mục gợi ý: đủ điểm và chưa mua).
    # Sự kiện mới mua vẫn có trong list (can_show = False): dùng làm gốc khi user chưa có
    # sự kiện nào hiện được. Có thể gồm sự kiện đã kết thúc, hàm gọi tự lọc
    if now_time is None:
        now_time = time.time()
    if user_id <= 0:
        return []
    score_list = get_user_score_list(user_id, now_time)
    if len(score_list) == 0 or score_list[0][0] <= 0:
        highest_score = 1.0
    else:
        highest_score = score_list[0][0]

    favorite_list = []
    for score, event_id, bought, recently_bought in score_list:
        if recently_bought == True:
            weight = 1.0
        elif score >= MIN_INTEREST_SCORE:
            weight = score / highest_score
        else:
            continue
        can_show = score >= MIN_INTEREST_SCORE and not (bought and HIDE_BOUGHT_EVENTS)
        favorite_list.append(
            {"event_id": event_id, "score": score, "weight": weight, "can_show": can_show}
        )
    favorite_list.sort(key=lambda favorite: (favorite["score"]), reverse=True)
    return favorite_list


def get_similar_event_by_other_event(favorite_event_list, exclude_event_id_list, count):
    # Lấy `count` sự kiện CHƯA KẾT THÚC giống các sự kiện gốc nhất, bỏ các sự kiện đã lấy.
    #   favorite_event_list  : các sự kiện gốc [{"event_id", "weight"}] (6 sự kiện ở part 0,
    #                          cả phiên dùng chung nên thứ tự xếp hạng không đổi giữa các lần gọi)
    #   exclude_event_id_list: sự kiện không lấy: đã lấy ở các part trước, sự kiện bị ẩn
    #                          (đã mua, điểm âm). Các sự kiện gốc luôn bị bỏ.
    #   count                : cần lấy bao nhiêu
    # Gọi lần 1 bỏ 6 gốc -> ra hạng 1..36; gọi lần 2 bỏ thêm 36 cái đó -> ra hạng 37..72...
    # Dùng danh sách bỏ ra chứ không dùng "vị trí bắt đầu": giữa 2 lần gọi có sự kiện kết thúc,
    # sự kiện mới, nên đếm vị trí sẽ bị lặp hoặc sót.
    #
    # Điểm giống của sự kiện X = trung bình có trọng số (weight) của cosine(X, từng gốc).
    # 1 lần nhân ma trận (mọi sự kiện x các gốc) nên lấy hạng 1..36 hay 300..336 tốn như nhau.
    # Trả về [[điểm giống, event_id], ...] giống nhất trước
    seed_vector_list = []
    weight_list = []
    for favorite in favorite_event_list:
        event_vector = get_event_vector("related", favorite["event_id"])
        # Sự kiện vừa tạo, chưa kịp có vector: không dùng làm gốc
        if event_vector is not None:
            seed_vector_list.append(event_vector)
            weight_list.append(favorite["weight"])
    if len(seed_vector_list) == 0 or count <= 0:
        return []

    id_list, similarity_matrix = get_similarity_to_vectors("related", seed_vector_list)
    if similarity_matrix is None:
        return []
    weight_array = numpy.array(weight_list, dtype=numpy.float32)
    score_array = similarity_matrix @ weight_array / weight_array.sum()

    exclude_id_set = set(exclude_event_id_list)
    for favorite in favorite_event_list:
        exclude_id_set.add(favorite["event_id"])
    candidate_list = []
    for position in numpy.argsort(-score_array):
        event_id = id_list[position]
        if event_id not in exclude_id_set:
            candidate_list.append([float(score_array[position]), event_id])

    # Bỏ sự kiện đã kết thúc (1 câu SQL), lấy `count` cái đầu
    not_ended_id_set = set(get_not_ended_event_ids([pair[1] for pair in candidate_list]))
    result_list = []
    for pair in candidate_list:
        if pair[1] in not_ended_id_set and len(result_list) < count:
            result_list.append(pair)
    return result_list


def get_fallback_events(exclude_event_id_list, count):
    # Hết sự kiện giống thì lấp bằng sự kiện hot, rồi sự kiện sắp diễn ra.
    # Trả về [[event_id, nguồn, điểm], ...]
    exclude_id_set = set(exclude_event_id_list)
    item_list = []
    for hot_row in find_hot_events_in_db(list(exclude_id_set), HOT_MIN_DAYS, count):
        item_list.append([hot_row["id"], "hot", float(hot_row["hot_score"])])
        exclude_id_set.add(hot_row["id"])
    if len(item_list) < count:
        for event_id in get_upcoming_event_ids(list(exclude_id_set), count - len(item_list)):
            item_list.append([event_id, "upcoming", None])
    return item_list


def prepare_next_events(feed_data, count):
    # Nạp thêm `count` sự kiện vào hàng đợi của phiên: sự kiện giống gốc (bỏ các sự kiện đã lấy
    # và sự kiện bị ẩn), thiếu thì lấy sự kiện hot / sắp diễn ra
    exclude_id_list = feed_data["used_id_list"] + feed_data["hide_id_list"]
    item_list = []
    for similarity, event_id in get_similar_event_by_other_event(
        feed_data["seed_list"], exclude_id_list, count
    ):
        item_list.append([event_id, "similar", similarity])
    if len(item_list) < count:
        taken_id_list = exclude_id_list + [item[0] for item in item_list]
        item_list += get_fallback_events(taken_id_list, count - len(item_list))
    feed_data["queue"] += item_list
    feed_data["used_id_list"] += [item[0] for item in item_list]


def start_feed(user_id, now_time):
    # Mở phiên mới: part 0 = 6 sự kiện điểm cao nhất + 6 sự kiện giống chúng,
    # chuẩn bị sẵn PREPARE_EVENT_FOR_NEXT_PART part tiếp theo.
    # Trả về dữ liệu tạm của phiên
    hide_id_list = get_event_ids_to_hide(user_id, now_time)
    hide_id_set = set(hide_id_list)

    # --- Bước 1: 6 sự kiện điểm cao nhất còn hiện được (chưa kết thúc, chưa mua, không bị ẩn) ---
    favorite_list = get_favorite_event_by_logs(user_id, now_time)
    not_ended_id_set = set(get_not_ended_event_ids([fav["event_id"] for fav in favorite_list]))
    favorite_item_list = []
    seed_list = []
    for favorite in favorite_list:
        event_id = favorite["event_id"]
        can_use = favorite["can_show"] and event_id in not_ended_id_set
        if can_use and event_id not in hide_id_set and len(favorite_item_list) < FEED_FAVORITE_PER_PAGE:
            favorite_item_list.append([event_id, "favorite", favorite["score"]])
            seed_list.append({"event_id": event_id, "weight": favorite["weight"]})
    # Chưa có sự kiện nào hiện được (ví dụ chỉ vừa mua vé): dùng sự kiện thích nhất làm gốc
    if len(seed_list) == 0:
        for favorite in favorite_list[:FEED_FAVORITE_PER_PAGE]:
            seed_list.append({"event_id": favorite["event_id"], "weight": favorite["weight"]})

    used_id_list = [item[0] for item in favorite_item_list]
    for seed in seed_list:
        if seed["event_id"] not in used_id_list:
            used_id_list.append(seed["event_id"])
    feed_data = {
        "user_id": user_id,
        "time": now_time,
        "seed_list": seed_list,
        "hide_id_list": hide_id_list,
        "used_id_list": used_id_list,
        "queue": [],
        "part_list": [],
    }

    # --- Bước 2: phần còn lại của part 0 + PREPARE_EVENT_FOR_NEXT_PART part chuẩn bị sẵn ---
    rest_count = FEED_PAGE_SIZE - len(favorite_item_list)
    prepare_next_events(feed_data, rest_count + PREPARE_EVENT_FOR_NEXT_PART * FEED_PAGE_SIZE)
    first_part = favorite_item_list + feed_data["queue"][:rest_count]
    feed_data["queue"] = feed_data["queue"][rest_count:]
    if len(first_part) > 0:
        feed_data["part_list"].append(first_part)
    return feed_data


SCORE_FIELD_BY_SOURCE = {"favorite": "interestScore", "similar": "relatedScore", "hot": "hotScore"}


def make_feed_event_list(item_list):
    # Lấy thông tin hiển thị cho 1 part, kèm nguồn (feedSource) và điểm
    event_list = get_not_ended_events_by_ids([item[0] for item in item_list])
    item_by_id = {item[0]: item for item in item_list}
    for event_data in event_list:
        item = item_by_id[event_data["id"]]
        event_data["feedSource"] = item[1]
        if item[1] in SCORE_FIELD_BY_SOURCE and item[2] is not None:
            event_data[SCORE_FIELD_BY_SOURCE[item[1]]] = round(item[2], 5)
    return event_list


def get_feed_page(user_id, session_id, part_of_sections, now_time):
    # 1 part của mục "Gợi ý cho bạn".
    #   - part_of_sections = 0, hoặc phiên không còn trong bộ nhớ tạm: mở phiên mới (mã mới)
    #   - part_of_sections = n: lấy part n của phiên. Part đã lấy rồi thì trả lại đúng part đó,
    #     part mới thì lấy 12 sự kiện từ hàng đợi; hàng đợi còn dưới 12 thì nạp thêm 36
    # Trả về (mã phiên, part thật sự trả về, list sự kiện, còn part sau không)
    feed_data = None
    if session_id != "" and part_of_sections > 0:
        feed_data = get_feed_cache(session_id, now_time)
        if feed_data is not None and feed_data["user_id"] != user_id:
            feed_data = None
    if feed_data is None:
        session_id = uuid.uuid4().hex
        feed_data = start_feed(user_id, now_time)
        part_of_sections = 0

    part_list = feed_data["part_list"]
    # Không cho nhảy cóc: xin part quá xa thì trả part kế tiếp
    if part_of_sections > len(part_list):
        part_of_sections = len(part_list)
    if part_of_sections == len(part_list) and len(part_list) < FEED_MAX_PARTS:
        new_part = feed_data["queue"][:FEED_PAGE_SIZE]
        feed_data["queue"] = feed_data["queue"][FEED_PAGE_SIZE:]
        if len(new_part) > 0:
            part_list.append(new_part)

    # Hàng đợi gần hết: nạp thêm PREPARE_EVENT_FOR_NEXT_PART part
    if len(feed_data["queue"]) < FEED_PAGE_SIZE and len(part_list) < FEED_MAX_PARTS:
        prepare_next_events(feed_data, PREPARE_EVENT_FOR_NEXT_PART * FEED_PAGE_SIZE)

    feed_data["time"] = now_time
    save_feed_cache(session_id, feed_data)

    if part_of_sections >= len(part_list):
        return session_id, part_of_sections, [], False
    event_list = make_feed_event_list(part_list[part_of_sections])
    has_more = len(feed_data["queue"]) > 0 and len(part_list) < FEED_MAX_PARTS
    return session_id, part_of_sections, event_list, has_more


# ================= TÌM KIẾM BẰNG CHỮ =================


def get_event_ids_by_vector(text, limit):
    # Xếp hạng sự kiện theo độ gần trong không gian vector giữa câu chữ và nội dung sự kiện.
    # Trả về list event_id
    id_list = []
    for near_pair in find_events_near_text(text, limit):
        id_list.append(near_pair[1])
    return id_list


def get_event_ids_by_keyword(text, limit, only_not_ended):
    # Xếp hạng sự kiện theo chữ khớp (full-text search của PostgreSQL, không phân biệt dấu).
    # Trả về list event_id
    id_list, coverage_by_id = get_keyword_matches(text, limit, only_not_ended)
    return id_list


def get_keyword_matches(text, limit, only_not_ended):
    # Như get_event_ids_by_keyword, kèm tỉ lệ từ khớp của từng sự kiện (khớp 2/4 từ -> 0.5).
    # Trả về (list event_id, dict event_id -> tỉ lệ từ khớp)
    id_list = []
    coverage_by_id = {}
    for row in search_events_by_keyword(text, limit, only_not_ended):
        id_list.append(row["id"])
        coverage_by_id[row["id"]] = row["matched_words"] / row["word_count"]
    return id_list, coverage_by_id


def keep_relevant_event_ids(text, vector_id_list, keyword_id_list, coverage_by_id):
    # Cổng lọc liên quan: bỏ sự kiện không liên quan thay vì luôn trả đủ top_k.
    #   - "khớp mạnh" = khớp >= SEARCH_MIN_WORD_COVERAGE số từ của câu tìm (không phân biệt dấu)
    #   - Gõ không dấu ("su kien am nhac") mà có sự kiện khớp mạnh: model vector không hiểu chữ
    #     không dấu nên chỉ tin từ khóa, giữ các sự kiện khớp mạnh
    #   - Còn lại: giữ sự kiện khớp mạnh, hoặc có độ giống MiniLM >= SEARCH_MIN_RELATED_SIMILARITY
    #     ("sửa xe máy" chỉ khớp 1/3 từ là "máy", MiniLM 0.13 -> bị bỏ)
    # Trả về (list vector, list từ khóa) đã lọc, giữ nguyên thứ tự
    strong_id_set = set()
    for event_id in keyword_id_list:
        if coverage_by_id[event_id] >= SEARCH_MIN_WORD_COVERAGE:
            strong_id_set.add(event_id)

    typed_without_accents = remove_accents(text) == text.lower()
    if typed_without_accents == True and len(strong_id_set) > 0:
        kept_vector_list = [event_id for event_id in vector_id_list if event_id in strong_id_set]
        kept_keyword_list = [event_id for event_id in keyword_id_list if event_id in strong_id_set]
        return kept_vector_list, kept_keyword_list

    # (vector đã chuẩn hóa độ dài 1 nên tích vô hướng chính là độ giống cosine)
    text_vector = convert_text_to_vector(text, RELATED_MODEL_NAME)

    def is_relevant(event_id):
        if event_id in strong_id_set:
            return True
        event_vector = get_event_vector("related", event_id)
        if event_vector is None:
            # sự kiện vừa tạo, chưa kịp có vector: chỉ giữ khi khớp mạnh (đã xét ở trên)
            return False
        return float(event_vector @ text_vector) >= SEARCH_MIN_RELATED_SIMILARITY

    kept_vector_list = [event_id for event_id in vector_id_list if is_relevant(event_id)]
    kept_keyword_list = [event_id for event_id in keyword_id_list if is_relevant(event_id)]
    return kept_vector_list, kept_keyword_list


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


def get_events_by_gemini(text, top_k):
    # Tìm bằng vector của Gemini, gộp RRF với sự kiện khớp ĐỦ mọi từ (tên riêng như "Đen Vâu")
    # --- Bước 1: nội dung các sự kiện chưa kết thúc (giống vector trong máy, thêm thành phố
    #     để câu như "âm nhạc ở Hà Nội" cũng hiểu được) ---
    row_list = get_all_event_texts()
    not_ended_id_list = get_not_ended_event_ids([row["id"] for row in row_list])
    event_id_list = []
    event_text_list = []
    for row in row_list:
        if row["id"] in not_ended_id_list:
            event_id_list.append(row["id"])
            event_text_list.append(make_event_text(row) + ". Thành phố: " + str(row["city"]))

    # --- Bước 2: xếp hạng bằng Gemini, bỏ sự kiện không liên quan ---
    pair_list = gemini_embedding.rank_by_similarity(text, event_id_list, event_text_list)
    gemini_id_list = []
    if len(pair_list) > 0:
        min_score = max(GEMINI_SEARCH_MIN_SCORE, pair_list[0][0] - GEMINI_SEARCH_MAX_GAP)
        for score, event_id in pair_list:
            if score >= min_score:
                gemini_id_list.append(event_id)

    # --- Bước 3: sự kiện khớp đủ mọi từ của câu tìm (không phân biệt dấu) ---
    keyword_id_list, coverage_by_id = get_keyword_matches(text, SEARCH_CANDIDATE_COUNT, True)
    full_match_id_list = []
    for event_id in keyword_id_list:
        if coverage_by_id[event_id] >= 1.0:
            full_match_id_list.append(event_id)

    # --- Bước 4: gộp RRF, lấy top_k ---
    merged_pair_list = merge_by_rrf(
        [gemini_id_list, full_match_id_list], [SEARCH_VECTOR_WEIGHT, SEARCH_KEYWORD_WEIGHT]
    )
    result_list = keep_top_not_ended_events(merged_pair_list, top_k, "searchScore")
    for event_data in result_list:
        event_data["vectorRank"] = 0
        if event_data["id"] in gemini_id_list:
            event_data["vectorRank"] = gemini_id_list.index(event_data["id"]) + 1
        event_data["keywordRank"] = 0
        if event_data["id"] in full_match_id_list:
            event_data["keywordRank"] = full_match_id_list.index(event_data["id"]) + 1
    return result_list


def get_events_by_text(text, top_k):
    # Ưu tiên Gemini; Gemini lỗi (mất mạng, hết quota, thiếu key) thì dùng model trong máy
    if SEARCH_USE_GEMINI:
        try:
            return get_events_by_gemini(text, top_k)
        except Exception as error:
            print(f"Tìm bằng Gemini lỗi, dùng model trong máy: {error}")
    return get_events_by_local_model(text, top_k)


def get_events_by_local_model(text, top_k):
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
    keyword_id_list, coverage_by_id = get_keyword_matches(text, SEARCH_CANDIDATE_COUNT, True)

    # --- Bước 2: bỏ sự kiện không liên quan (câu như "sửa xe máy" thì trả rỗng) ---
    vector_id_list, keyword_id_list = keep_relevant_event_ids(
        text, vector_id_list, keyword_id_list, coverage_by_id
    )

    # --- Bước 3: gộp bằng RRF, giữ top_k sự kiện chưa kết thúc ---
    merged_pair_list = merge_by_rrf(
        [vector_id_list, keyword_id_list], [SEARCH_VECTOR_WEIGHT, SEARCH_KEYWORD_WEIGHT]
    )
    result_list = keep_top_not_ended_events(merged_pair_list, top_k, "searchScore")

    # --- Bước 4: kèm hạng theo từng cách để dễ kiểm tra ---
    for event_data in result_list:
        event_data["vectorRank"] = 0
        if event_data["id"] in vector_id_list:
            event_data["vectorRank"] = vector_id_list.index(event_data["id"]) + 1
        event_data["keywordRank"] = 0
        if event_data["id"] in keyword_id_list:
            event_data["keywordRank"] = keyword_id_list.index(event_data["id"]) + 1
    return result_list
