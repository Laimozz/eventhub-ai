# Nghiệp vụ gợi ý và tìm kiếm sự kiện:
#   get_feed_page      : mục "Gợi ý cho bạn" ở trang chủ (GET /recommend/feed), mỗi part 12 sự kiện:
#                        part 0 = 6 sự kiện user thích nhất + 6 sự kiện giống,
#                        part sau lấy từ bộ nhớ tạm (luôn chuẩn bị sẵn 3 part)
#   get_similar_events : sự kiện giống 1 sự kiện (trang chi tiết, GET /recommend/similar/{id})
#   get_events_by_text : tìm kiếm bằng mô tả (GET /search)
# Câu SQL ở repositories/event_repository.py, điểm yêu thích ở services/score_service.py,
# vector ở ai/vector_store.py, ai/embedding.py, ai/gemini_embedding.py.

# từ file: config.py - các con số cho phần gợi ý và tìm kiếm, tên model tìm kiếm
from config import (
    MIN_INTEREST_SCORE,
    SEARCH_MODEL_NAME,
    RELATED_MODEL_NAME,
    SEARCH_USE_GEMINI,
    HIDE_BELOW_SCORE,
    SESSION_CLOSE_MINUTES,
)

# thư viện chuẩn Python: threading, uuid - bộ nhớ tạm các part gợi ý của từng phiên, mã phiên
import threading
import uuid

# từ file: services/score_service.py - danh sách điểm yêu thích của user
# (mỗi dòng: [điểm bây giờ, event_id, đã mua, mới mua])
from services.score_service import get_user_score_list

# từ file: repositories/event_repository.py - các câu truy vấn sự kiện
from repositories.event_repository import (
    get_not_ended_events_by_ids,
    get_not_ended_event_ids,
    find_hot_events_in_db,
    get_upcoming_event_ids,
    search_events_by_keyword,
    get_all_event_texts,
    remove_accents,
)

# từ file: ai/vector_store.py - vector của 1 sự kiện, sự kiện gần nhất, độ giống với nhóm sự kiện gốc
from ai.vector_store import get_event_vector, find_nearest_events, get_similarity_to_events

# từ file: ai/embedding.py - đổi chữ thành vector (model trong máy)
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
#   - Part 0: FEED_FAVORITE_PER_PAGE = 6 sự kiện điểm cao nhất + 6 sự kiện giống 6 sự kiện đó
#     (6 sự kiện đó làm GỐC cho cả phiên). Đồng thời chuẩn bị sẵn PREPARE_EVENT_FOR_NEXT_PART
#     part tiếp theo (3 x 12 = 36 sự kiện) trong bộ nhớ tạm.
#   - Bấm "Xem thêm" (part_of_sections = 1, 2, ...): lấy 12 sự kiện trong bộ nhớ tạm. Bộ nhớ tạm
#     còn dưới 12 thì nạp thêm 36 sự kiện tiếp theo (giống gốc ít hơn, bỏ các sự kiện đã lấy).
#   - Hết sự kiện giống thì lấy sự kiện hot, rồi sự kiện sắp diễn ra.
FEED_PAGE_SIZE = 12
FEED_FAVORITE_PER_PAGE = 6
PREPARE_EVENT_FOR_NEXT_PART = 3
FEED_MAX_PARTS = 20  # tối đa 20 part (240 sự kiện) cho 1 phiên, giới hạn bộ nhớ tạm
# Nguồn của card -> trường điểm trong EventItem
SCORE_FIELD_BY_SOURCE = {"favorite": "interestScore", "similar": "relatedScore", "hot": "hotScore"}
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
# Cổng lọc liên quan (chỉ dùng khi tìm bằng model trong máy): bỏ sự kiện không liên quan thay vì
# luôn trả đủ top_k. Điểm của e5-small dồn sát nhau (câu "sửa xe máy" được 0.83, cao hơn
# "live music concert" 0.80) nên không đặt ngưỡng trên e5 được. Model RELATED_MODEL_NAME (MiniLM)
# tách rõ hơn: câu liên quan, sự kiện đứng đầu được 0.35 - 0.75; câu không liên quan ("sửa xe máy",
# "mua bảo hiểm ô tô", "asdfgh") chỉ 0.11 - 0.23. Trên 42 câu của e2e_test/embedding_models,
# sự kiện đúng thấp nhất được 0.285 ("bán hàng online livestream" -> hội thảo thương mại điện tử).
# -> vẫn xếp hạng bằng e5, chỉ giữ sự kiện có độ giống MiniLM >= ngưỡng này,
#    hoặc khớp mạnh theo từ khóa (xem SEARCH_MIN_WORD_COVERAGE).
SEARCH_MIN_RELATED_SIMILARITY = 0.27
# Khớp mạnh = khớp ít nhất bấy nhiêu phần số từ của câu tìm (không phân biệt dấu): "su kien am nhac"
# khớp "âm nhạc" là 2/4 = 0.5. Câu gõ không dấu thì chỉ tin các sự kiện khớp mạnh,
# vì cả 2 model vector đều hiểu kém chữ không dấu.
SEARCH_MIN_WORD_COVERAGE = 0.5
# Ngưỡng lọc kết quả Gemini, đo ngày 04/12/2026 trên 28 sự kiện chưa kết thúc:
#   câu liên quan: sự kiện đúng được 0.65 - 0.73 ("chạy bộ cuối tuần" -> Marathon 0.67)
#   câu không liên quan: điểm cao nhất chỉ 0.56 - 0.61 ("sua xe may" 0.605, "asdfgh qwerty" 0.561)
# -> giữ sự kiện có điểm >= GEMINI_SEARCH_MIN_SCORE
#    và không kém sự kiện đứng đầu quá GEMINI_SEARCH_MAX_GAP (bỏ đuôi ít liên quan)
GEMINI_SEARCH_MIN_SCORE = 0.63
GEMINI_SEARCH_MAX_GAP = 0.08
# Sự kiện hot = số vé đã bán / số ngày đã mở bán
# (ít nhất HOT_MIN_DAYS ngày, tránh chia cho số quá nhỏ)
HOT_MIN_DAYS = 1.0

# Bộ nhớ tạm của mục "Gợi ý cho bạn": session_id -> dữ liệu của phiên (dict + khóa, trên RAM).
# Mỗi phiên chỉ vài chục số nguyên, tự xóa sau SESSION_CLOSE_MINUTES phút không dùng.
# Khi chạy nhiều process / nhiều máy thì đổi sang Redis (key = session_id, có TTL).
feed_cache = {}
feed_cache_lock = threading.Lock()


# ================= GỢI Ý CHO BẠN (nhiều part) =================


def get_feed_page(user_id, session_id, part_of_sections, now_time):
    # 1 part của mục "Gợi ý cho bạn".
    #   - part_of_sections = 0, hoặc phiên không còn trong bộ nhớ tạm: mở phiên mới (mã mới)
    #   - part_of_sections = n: lấy part n của phiên. Part đã lấy rồi thì trả lại đúng part đó,
    #     part mới thì lấy 12 sự kiện từ hàng đợi; hàng đợi còn dưới 12 thì nạp thêm 36
    # Trả về (mã phiên, part thật sự trả về, list EventItem, còn part sau không)

    # --- Bước 1: lấy phiên đang có trong bộ nhớ tạm (dọn luôn các phiên quá hạn) ---
    feed_data = None
    if session_id != "" and part_of_sections > 0:
        with feed_cache_lock:
            for old_session_id in list(feed_cache):
                if now_time - feed_cache[old_session_id]["time"] > SESSION_CLOSE_MINUTES * 60:
                    del feed_cache[old_session_id]
            feed_data = feed_cache.get(session_id)
        if feed_data is not None and feed_data["user_id"] != user_id:
            feed_data = None

    # --- Bước 2: chưa có phiên thì mở phiên mới từ điểm yêu thích của user ---
    if feed_data is None:
        session_id = uuid.uuid4().hex
        part_of_sections = 0

        # 2a. Đọc điểm yêu thích (khách chưa đăng nhập thì không có), chia ra:
        #     - sự kiện bị ẩn: điểm âm rõ (hay bị lướt qua), hoặc đã mua (đã có vé)
        #     - sự kiện yêu thích: đủ điểm, hoặc mới mua; weight = điểm / điểm cao nhất (mới mua = 1)
        score_list = []
        if user_id > 0:
            score_list = get_user_score_list(user_id, now_time)
        highest_score = 1.0
        if len(score_list) > 0 and score_list[0][0] > 0:
            highest_score = score_list[0][0]
        hide_id_list = []
        favorite_list = []
        for score, event_id, bought, recently_bought in score_list:
            if score < HIDE_BELOW_SCORE or (bought == True and HIDE_BOUGHT_EVENTS == True):
                hide_id_list.append(event_id)
            if recently_bought == True:
                weight = 1.0
            elif score >= MIN_INTEREST_SCORE:
                weight = score / highest_score
            else:
                continue
            can_show = score >= MIN_INTEREST_SCORE and not (bought and HIDE_BOUGHT_EVENTS)
            favorite_list.append([event_id, score, weight, can_show])

        # 2b. 6 sự kiện điểm cao nhất còn hiện được (chưa kết thúc, chưa mua, không bị ẩn)
        #     vào part 0 và làm GỐC của phiên
        not_ended_id_list = get_not_ended_event_ids([favorite[0] for favorite in favorite_list])
        favorite_item_list = []
        seed_list = []
        for event_id, score, weight, can_show in favorite_list:
            can_use = can_show and event_id in not_ended_id_list and event_id not in hide_id_list
            if can_use and len(favorite_item_list) < FEED_FAVORITE_PER_PAGE:
                favorite_item_list.append([event_id, "favorite", score])
                seed_list.append({"event_id": event_id, "weight": weight})
        # Chưa có sự kiện nào hiện được (ví dụ chỉ vừa mua vé): dùng sự kiện thích nhất làm gốc
        if len(seed_list) == 0:
            for event_id, score, weight, can_show in favorite_list[:FEED_FAVORITE_PER_PAGE]:
                seed_list.append({"event_id": event_id, "weight": weight})

        # 2c. Dữ liệu của phiên: mỗi card là [event_id, nguồn, điểm]
        used_id_list = [item[0] for item in favorite_item_list]
        for seed in seed_list:
            if seed["event_id"] not in used_id_list:
                used_id_list.append(seed["event_id"])
        feed_data = {
            "user_id": user_id,
            "time": now_time,
            "seed_list": seed_list,  # các sự kiện gốc
            "hide_id_list": hide_id_list,  # không bao giờ gợi ý
            "used_id_list": used_id_list,  # đã lấy (không lấy lại)
            "queue": [],  # card đã chuẩn bị, chờ lấy ra
            "part_list": [],  # các part đã trả, mỗi part là list card
        }

        # 2d. Phần còn lại của part 0 + PREPARE_EVENT_FOR_NEXT_PART part chuẩn bị sẵn
        rest_count = FEED_PAGE_SIZE - len(favorite_item_list)
        prepare_next_events(feed_data, rest_count + PREPARE_EVENT_FOR_NEXT_PART * FEED_PAGE_SIZE)
        first_part = favorite_item_list + feed_data["queue"][:rest_count]
        feed_data["queue"] = feed_data["queue"][rest_count:]
        if len(first_part) > 0:
            feed_data["part_list"].append(first_part)

    # --- Bước 3: lấy part được xin (không cho nhảy cóc: xin part quá xa thì trả part kế tiếp) ---
    part_list = feed_data["part_list"]
    if part_of_sections > len(part_list):
        part_of_sections = len(part_list)
    if part_of_sections == len(part_list) and len(part_list) < FEED_MAX_PARTS:
        new_part = feed_data["queue"][:FEED_PAGE_SIZE]
        feed_data["queue"] = feed_data["queue"][FEED_PAGE_SIZE:]
        if len(new_part) > 0:
            part_list.append(new_part)

    # --- Bước 4: hàng đợi gần hết thì nạp thêm PREPARE_EVENT_FOR_NEXT_PART part, lưu phiên ---
    if len(feed_data["queue"]) < FEED_PAGE_SIZE and len(part_list) < FEED_MAX_PARTS:
        prepare_next_events(feed_data, PREPARE_EVENT_FOR_NEXT_PART * FEED_PAGE_SIZE)
    feed_data["time"] = now_time
    with feed_cache_lock:
        feed_cache[session_id] = feed_data
    if part_of_sections >= len(part_list):
        return session_id, part_of_sections, [], False

    # --- Bước 5: thông tin hiển thị của part (EventItem), kèm nguồn (feedSource) và điểm ---
    item_list = part_list[part_of_sections]
    event_list = get_not_ended_events_by_ids([item[0] for item in item_list])
    item_by_id = {item[0]: item for item in item_list}
    for event_item in event_list:
        item = item_by_id[event_item.id]
        event_item.feedSource = item[1]
        if item[1] in SCORE_FIELD_BY_SOURCE and item[2] is not None:
            setattr(event_item, SCORE_FIELD_BY_SOURCE[item[1]], round(item[2], 5))
    has_more = len(feed_data["queue"]) > 0 and len(part_list) < FEED_MAX_PARTS
    return session_id, part_of_sections, event_list, has_more


def prepare_next_events(feed_data, count):
    # Nạp thêm `count` card vào hàng đợi của phiên (get_feed_page gọi lúc mở phiên và khi gần hết):
    # sự kiện CHƯA KẾT THÚC giống các sự kiện gốc nhất, thiếu thì lấy sự kiện hot / sắp diễn ra.
    # Bỏ các sự kiện đã lấy, bị ẩn và chính các gốc. Dùng danh sách bỏ ra chứ không nhớ
    # "đang ở vị trí thứ mấy": giữa 2 lần nạp có sự kiện kết thúc / sự kiện mới, đếm vị trí sẽ sai.
    exclude_id_list = feed_data["used_id_list"] + feed_data["hide_id_list"]
    item_list = []

    # --- Bước 1: sự kiện giống các gốc (điểm = trung bình có trọng số độ giống với từng gốc) ---
    if count > 0:
        seed_id_list = [seed["event_id"] for seed in feed_data["seed_list"]]
        weight_list = [seed["weight"] for seed in feed_data["seed_list"]]
        skip_id_set = set(exclude_id_list) | set(seed_id_list)
        candidate_list = []
        for score, event_id in get_similarity_to_events("related", seed_id_list, weight_list):
            if event_id not in skip_id_set:
                candidate_list.append([score, event_id])
        not_ended_id_list = get_not_ended_event_ids([pair[1] for pair in candidate_list])
        not_ended_id_set = set(not_ended_id_list)
        for score, event_id in candidate_list:
            if event_id in not_ended_id_set and len(item_list) < count:
                item_list.append([event_id, "similar", score])

    # --- Bước 2: thiếu thì lấp bằng sự kiện hot (vé bán / ngày mở bán), rồi sự kiện sắp diễn ra ---
    if len(item_list) < count:
        need_count = count - len(item_list)
        skip_id_set = set(exclude_id_list + [item[0] for item in item_list])
        fallback_list = []
        for hot_row in find_hot_events_in_db(list(skip_id_set), HOT_MIN_DAYS, need_count):
            fallback_list.append([hot_row["id"], "hot", float(hot_row["hot_score"])])
            skip_id_set.add(hot_row["id"])
        if len(fallback_list) < need_count:
            upcoming_count = need_count - len(fallback_list)
            for event_id in get_upcoming_event_ids(list(skip_id_set), upcoming_count):
                fallback_list.append([event_id, "upcoming", None])
        item_list = item_list + fallback_list

    feed_data["queue"] += item_list
    feed_data["used_id_list"] += [item[0] for item in item_list]


# ================= SỰ KIỆN GIỐNG 1 SỰ KIỆN (trang chi tiết) =================


def get_similar_events(event_id, top_k):
    # Sự kiện giống 1 sự kiện (mục "Có thể bạn cũng thích" ở trang chi tiết sự kiện).
    # Chỉ dựa vào vector: lấy RELATED_CANDIDATE_COUNT sự kiện gần nhất (bỏ chính nó),
    # giữ top_k sự kiện chưa kết thúc. Sự kiện chưa có vector (vừa tạo) thì list rỗng
    event_vector = get_event_vector("related", event_id)
    if event_vector is None:
        return []
    near_list = []
    # Lấy thêm 1 vì chính sự kiện đó luôn đứng đầu (giống chính nó nhất)
    for similarity, near_id in find_nearest_events("related", event_vector, RELATED_CANDIDATE_COUNT + 1):
        if near_id != event_id and len(near_list) < RELATED_CANDIDATE_COUNT:
            near_list.append([similarity, near_id])

    similarity_by_id = {pair[1]: pair[0] for pair in near_list}
    event_list = get_not_ended_events_by_ids([pair[1] for pair in near_list])[:top_k]
    for event_item in event_list:
        event_item.similarity = round(similarity_by_id[event_item.id], 5)
    return event_list


# ================= TÌM KIẾM BẰNG MÔ TẢ =================


def get_events_by_text(text, top_k):
    # Tìm sự kiện CHƯA KẾT THÚC bằng câu người dùng gõ, lai 2 cách rồi gộp bằng RRF:
    #   - theo nghĩa (vector): "nhạc sống cuối tuần" ra "live concert".
    #     Ưu tiên Gemini embedding; Gemini lỗi (mất mạng, hết quota, thiếu key) hoặc tắt
    #     (SEARCH_USE_GEMINI) thì dùng model trong máy (e5 + cổng lọc MiniLM)
    #   - theo từ khóa (full-text của PostgreSQL): bắt đúng tên riêng "Đen Vâu", "Marathon"
    # Trả về list EventItem, kèm điểm RRF (searchScore), hạng theo vector, hạng theo từ khóa
    # (0 = không có)

    # --- Bước 1: tìm theo từ khóa trong DB, kèm tỉ lệ từ khớp (khớp 2/4 từ -> 0.5) ---
    keyword_id_list = []
    coverage_by_id = {}
    for row in search_events_by_keyword(text, SEARCH_CANDIDATE_COUNT, True):
        keyword_id_list.append(row["id"])
        coverage_by_id[row["id"]] = row["matched_words"] / row["word_count"]

    # --- Bước 2: tìm theo nghĩa bằng Gemini embedding ---
    vector_id_list = None
    if SEARCH_USE_GEMINI:
        try:
            # 2a. Nội dung các sự kiện chưa kết thúc (thêm thành phố để câu như
            #     "âm nhạc ở Hà Nội" cũng hiểu được)
            event_id_list = []
            event_text_list = []
            for row in get_all_event_texts(True):
                event_id_list.append(row["id"])
                event_text_list.append(make_event_text(row) + ". Thành phố: " + str(row["city"]))
            # 2b. Xếp hạng bằng Gemini, bỏ sự kiện không liên quan (điểm thấp, hoặc kém xa top 1)
            pair_list = gemini_embedding.rank_by_similarity(text, event_id_list, event_text_list)
            gemini_id_list = []
            if len(pair_list) > 0:
                min_score = max(GEMINI_SEARCH_MIN_SCORE, pair_list[0][0] - GEMINI_SEARCH_MAX_GAP)
                for score, event_id in pair_list:
                    if score >= min_score:
                        gemini_id_list.append(event_id)
            vector_id_list = gemini_id_list
            # 2c. Gemini hiểu nghĩa tốt nên bảng từ khóa chỉ giữ sự kiện khớp ĐỦ mọi từ
            #     (tên riêng như "Đen Vâu")
            full_match_id_list = []
            for event_id in keyword_id_list:
                if coverage_by_id[event_id] >= 1.0:
                    full_match_id_list.append(event_id)
            keyword_id_list = full_match_id_list
        except Exception as error:
            print(f"Tìm bằng Gemini lỗi, dùng model trong máy: {error}")
            vector_id_list = None

    # --- Bước 3: Gemini tắt / lỗi thì tìm theo nghĩa bằng model trong máy ---
    if vector_id_list is None:
        # 3a. 50 sự kiện gần câu tìm nhất trong không gian vector "search" (e5), bỏ sự kiện
        #     đã kết thúc trước khi gộp để thứ hạng 2 bảng tính trên cùng tập sự kiện
        text_vector = convert_text_to_vector(text, SEARCH_MODEL_NAME)
        near_id_list = []
        for similarity, event_id in find_nearest_events("search", text_vector, SEARCH_CANDIDATE_COUNT):
            near_id_list.append(event_id)
        not_ended_id_list = get_not_ended_event_ids(near_id_list)
        vector_id_list = [event_id for event_id in near_id_list if event_id in not_ended_id_list]

        # 3b. Cổng lọc liên quan (câu như "sửa xe máy" thì trả rỗng):
        #     - "khớp mạnh" = khớp >= SEARCH_MIN_WORD_COVERAGE số từ của câu tìm
        #     - gõ không dấu mà có sự kiện khớp mạnh: model vector không hiểu chữ không dấu,
        #       chỉ giữ các sự kiện khớp mạnh
        #     - còn lại: giữ sự kiện khớp mạnh, hoặc có độ giống MiniLM >= ngưỡng
        strong_id_set = set()
        for event_id in keyword_id_list:
            if coverage_by_id[event_id] >= SEARCH_MIN_WORD_COVERAGE:
                strong_id_set.add(event_id)
        typed_without_accents = remove_accents(text) == text.lower()
        if typed_without_accents == True and len(strong_id_set) > 0:
            relevant_id_set = strong_id_set
        else:
            # vector đã chuẩn hóa độ dài 1 nên tích vô hướng chính là độ giống cosine.
            # Sự kiện vừa tạo, chưa có vector: chỉ giữ khi khớp mạnh
            related_text_vector = convert_text_to_vector(text, RELATED_MODEL_NAME)
            relevant_id_set = set(strong_id_set)
            for event_id in vector_id_list + keyword_id_list:
                event_vector = get_event_vector("related", event_id)
                if event_vector is not None:
                    if float(event_vector @ related_text_vector) >= SEARCH_MIN_RELATED_SIMILARITY:
                        relevant_id_set.add(event_id)
        vector_id_list = [event_id for event_id in vector_id_list if event_id in relevant_id_set]
        keyword_id_list = [event_id for event_id in keyword_id_list if event_id in relevant_id_set]

    # --- Bước 4: gộp 2 bảng bằng RRF ---
    merged_pair_list = merge_by_rrf(
        [vector_id_list, keyword_id_list], [SEARCH_VECTOR_WEIGHT, SEARCH_KEYWORD_WEIGHT]
    )

    # --- Bước 5: thông tin hiển thị của top_k sự kiện chưa kết thúc, kèm điểm và hạng ---
    score_by_id = {pair[1]: pair[0] for pair in merged_pair_list}
    event_list = get_not_ended_events_by_ids([pair[1] for pair in merged_pair_list])[:top_k]
    for event_item in event_list:
        event_item.searchScore = round(score_by_id[event_item.id], 5)
        event_item.vectorRank = 0
        if event_item.id in vector_id_list:
            event_item.vectorRank = vector_id_list.index(event_item.id) + 1
        event_item.keywordRank = 0
        if event_item.id in keyword_id_list:
            event_item.keywordRank = keyword_id_list.index(event_item.id) + 1
    return event_list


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
