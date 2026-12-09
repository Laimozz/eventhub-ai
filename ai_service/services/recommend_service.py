# Nghiệp vụ gợi ý và tìm kiếm sự kiện (chỉ dùng vector Gemini):
#   get_feed_page      : mục "Gợi ý cho bạn" ở trang chủ (GET /recommend/feed), mỗi part 12 sự kiện
#   get_similar_events : sự kiện giống 1 sự kiện (trang chi tiết, GET /recommend/similar/{id})
#   get_events_by_text : tìm kiếm bằng mô tả (GET /search)
#
# Mỗi bước gọi 1 lớp và nhận về lớp thực thể:
#   InteractionScoreService.get_user_scores        -> list UserEventScore (điểm yêu thích)
#   EventVectorStore.find_similar_events            -> list EventMatch     (sự kiện giống)
#   EventVectorStore.find_nearest_events            -> list EventMatch     (sự kiện gần câu tìm)
#   RecommendationEventRepository.find_hot_events   -> list EventMatch     (sự kiện hot / sắp diễn ra)
#   RecommendationEventRepository.get_not_ended_events_by_ids -> list EventItem (để hiển thị)

# thư viện chuẩn Python: threading, uuid - bộ nhớ tạm các phiên gợi ý, mã phiên
import threading
import uuid

# từ file: config.py - các con số của phần gợi ý
from config import (
    MIN_INTEREST_SCORE,
    HIDE_BELOW_SCORE,
    SESSION_CLOSE_MINUTES,
    BUY_MEMORY_DAYS,
)

# từ file: services/score_service.py - điểm yêu thích của user
from services.score_service import get_user_scores

# từ file: schemas/score_schema.py - điểm yêu thích của 1 sự kiện
from schemas.score_schema import UserEventScore

# từ file: repositories/event_repository.py - thông tin hiển thị, sự kiện hot
from repositories.event_repository import get_not_ended_events_by_ids, find_hot_events

# từ file: ai/vector_store.py - tìm trong kho vector sự kiện
from ai.vector_store import find_similar_events, find_nearest_events

# từ file: ai/gemini_embedding.py - đổi câu tìm kiếm thành vector
from ai.gemini_embedding import convert_query_to_vector

# từ file: schemas/recommend_schema.py - sự kiện kèm điểm, kết quả 1 part gợi ý
from schemas.recommend_schema import EventItem, EventMatch, FeedResponse, FeedSession

# ====== Hằng số chỉ dùng trong file này ======
# Mục "Gợi ý cho bạn": mỗi part (1 lần hiện) FEED_PAGE_SIZE = 12 sự kiện.
#   Part 0 = FEED_FAVORITE_PER_PAGE = 6 sự kiện user thích nhất + các sự kiện giống chúng,
#   bấm "Xem thêm" thì lấy 12 sự kiện tiếp theo của danh sách đã xếp sẵn lúc mở phiên.
#   Hết sự kiện giống thì lấp bằng sự kiện hot, rồi sự kiện sắp diễn ra.
FEED_PAGE_SIZE = 12
FEED_FAVORITE_PER_PAGE = 6
FEED_MAX_PARTS = 20  # tối đa 20 part (240 sự kiện) cho 1 phiên
SECONDS_PER_DAY = 86400
# Sự kiện đã mua thì không gợi ý lại (user đã có vé rồi), nhưng vẫn làm gốc tìm sự kiện giống
HIDE_BOUGHT_EVENTS = True
# Nguồn của card -> trường điểm trong EventItem
SCORE_FIELD_BY_SOURCE = {"favorite": "interestScore", "similar": "relatedScore", "hot": "hotScore"}
# Sự kiện hot = số vé đã bán / số ngày đã mở bán (ít nhất HOT_MIN_DAYS ngày)
HOT_MIN_DAYS = 1.0
# Trang chi tiết: lấy chừng này sự kiện giống nhất rồi mới bỏ sự kiện đã kết thúc
RELATED_CANDIDATE_COUNT = 100
# Tìm kiếm: lấy chừng này sự kiện gần câu tìm nhất, rồi lọc bằng 2 ngưỡng dưới đây.
# Đo trên dữ liệu thật: câu liên quan thì sự kiện đúng được 0.65 - 0.73, câu không liên quan
# ("sửa xe máy", "asdfgh") thì sự kiện cao nhất chỉ 0.56 - 0.61
# -> giữ sự kiện có điểm >= SEARCH_MIN_SCORE
#    và không kém sự kiện đứng đầu quá SEARCH_MAX_GAP (bỏ đuôi ít liên quan)
SEARCH_CANDIDATE_COUNT = 50
SEARCH_MIN_SCORE = 0.63
SEARCH_MAX_GAP = 0.08

# Bộ nhớ tạm của mục "Gợi ý cho bạn": session_id -> FeedSession, tự xóa sau
# SESSION_CLOSE_MINUTES phút không dùng. Chạy nhiều process / nhiều máy thì đổi sang Redis.
feed_cache: dict[str, FeedSession] = {}
feed_cache_lock = threading.Lock()


# ================= GỢI Ý CHO BẠN =================


def get_feed_page(
    user_id: int, session_id: str, part_of_sections: int, now_time: float
) -> FeedResponse:
    # 1 part của mục "Gợi ý cho bạn".
    #   part_of_sections = 0 (hoặc phiên đã hết hạn): mở phiên mới, xếp sẵn cả danh sách gợi ý
    #   part_of_sections = n: lấy 12 sự kiện thứ n của danh sách đã xếp
    # Trả về: FeedResponse (mã phiên, part trả về, list EventItem của part, còn part sau không)

    # --- Bước 1: lấy phiên đang có trong bộ nhớ tạm (dọn luôn các phiên quá hạn) ---
    feed_data: FeedSession | None = None
    if session_id != "" and part_of_sections > 0:
        with feed_cache_lock:
            for old_session_id in list(feed_cache):
                if now_time - feed_cache[old_session_id].time > SESSION_CLOSE_MINUTES * 60:
                    del feed_cache[old_session_id]
            feed_data = feed_cache.get(session_id)
        if feed_data is not None and feed_data.user_id != user_id:
            feed_data = None

    # --- Bước 2: chưa có phiên thì mở phiên mới ---
    if feed_data is None:
        session_id = uuid.uuid4().hex
        part_of_sections = 0

        # 2a. Điểm yêu thích của user (khách chưa đăng nhập thì không có), chia ra:
        #     - sự kiện bị ẩn: điểm âm rõ (hay bị lướt qua) hoặc đã mua
        #     - sự kiện yêu thích: đủ điểm, hoặc mới mua; trọng số = điểm / điểm cao nhất
        score_list: list[UserEventScore] = []
        if user_id > 0:
            score_list = get_user_scores(user_id, now_time)
        highest_score = 1.0
        if len(score_list) > 0 and score_list[0]["value"] > 0:
            highest_score = score_list[0]["value"]
        hide_id_list: list[int] = []  # id sự kiện không gợi ý lại
        favorite_list: list[EventMatch] = []  # nguồn "favorite", score = điểm yêu thích
        seed_id_list: list[int] = []  # id sự kiện gốc để tìm sự kiện giống (tối đa 6)
        weight_list: list[float] = []  # trọng số của từng sự kiện gốc, cùng thứ tự seed_id_list
        for event_score in score_list:
            bought = event_score.get("bought", False)
            recently_bought = (
                "bought_time" in event_score
                and now_time - event_score["bought_time"] < BUY_MEMORY_DAYS * SECONDS_PER_DAY
            )
            if event_score["value"] < HIDE_BELOW_SCORE or (bought and HIDE_BOUGHT_EVENTS):
                hide_id_list.append(event_score["event_id"])
            elif event_score["value"] >= MIN_INTEREST_SCORE:
                favorite_list.append(
                    EventMatch(event_id=event_score["event_id"], score=event_score["value"], source="favorite")
                )
            if (recently_bought or event_score["value"] >= MIN_INTEREST_SCORE) and len(seed_id_list) < FEED_FAVORITE_PER_PAGE:
                seed_id_list.append(event_score["event_id"])
                weight_list.append(1.0 if recently_bought else event_score["value"] / highest_score)

        # 2b. Sự kiện giống các sự kiện gốc (kho vector Gemini)
        similar_list: list[EventMatch] = find_similar_events(seed_id_list, weight_list)

        # 2c. Sự kiện hot / sắp diễn ra để lấp chỗ trống
        hot_list: list[EventMatch] = find_hot_events(hide_id_list, HOT_MIN_DAYS, FEED_MAX_PARTS * FEED_PAGE_SIZE)

        # 2d. Xếp danh sách: 6 sự kiện yêu thích, rồi sự kiện giống, rồi sự kiện hot
        #     (không lặp sự kiện, bỏ sự kiện bị ẩn)
        match_list: list[EventMatch] = []
        used_id_set: set[int] = set(hide_id_list)  # id đã nhận hoặc bị ẩn, để bỏ trùng
        for match in favorite_list[:FEED_FAVORITE_PER_PAGE] + similar_list + hot_list:
            if match.event_id not in used_id_set:
                match_list.append(match)
                used_id_set.add(match.event_id)

        # 2e. Thông tin hiển thị (EventItem) của các sự kiện chưa kết thúc, kèm nguồn và điểm
        match_by_id: dict[int, EventMatch] = {match.event_id: match for match in match_list}
        event_list: list[EventItem] = get_not_ended_events_by_ids([match.event_id for match in match_list])
        event_list = event_list[: FEED_MAX_PARTS * FEED_PAGE_SIZE]
        for event_item in event_list:
            match = match_by_id[event_item.id]
            event_item.feedSource = match.source
            if match.source in SCORE_FIELD_BY_SOURCE:
                setattr(event_item, SCORE_FIELD_BY_SOURCE[match.source], round(match.score, 5))
        feed_data = FeedSession(user_id=user_id, time=now_time, event_list=event_list)

    # --- Bước 3: lấy part được xin, lưu lại phiên ---
    feed_data.time = now_time
    with feed_cache_lock:
        feed_cache[session_id] = feed_data
    start = part_of_sections * FEED_PAGE_SIZE
    part_event_list = feed_data.event_list[start:start + FEED_PAGE_SIZE]
    has_more = start + FEED_PAGE_SIZE < len(feed_data.event_list)
    return FeedResponse(
        user_id=user_id,
        session_id=session_id,
        part=part_of_sections,
        has_more=has_more,
        event_list=part_event_list,
    )


# ================= SỰ KIỆN GIỐNG 1 SỰ KIỆN (trang chi tiết) =================


def get_similar_events(event_id: int, top_k: int) -> list[EventItem]:
    # Sự kiện giống 1 sự kiện (mục "Có thể bạn cũng thích" ở trang chi tiết sự kiện).
    # Sự kiện chưa có vector (vừa tạo) thì list rỗng
    match_list = find_similar_events([event_id], [1.0])[:RELATED_CANDIDATE_COUNT]
    score_by_id = {match.event_id: match.score for match in match_list}
    event_list = get_not_ended_events_by_ids([match.event_id for match in match_list])[:top_k]
    for event_item in event_list:
        event_item.similarity = round(score_by_id[event_item.id], 5)
    return event_list


# ================= TÌM KIẾM BẰNG MÔ TẢ =================


def get_events_by_text(text: str, top_k: int) -> list[EventItem]:
    # Tìm sự kiện CHƯA KẾT THÚC theo nghĩa của câu người dùng gõ (vector Gemini):
    # "nhạc sống cuối tuần" vẫn ra "live concert" dù không trùng chữ nào.
    # Trả về list EventItem kèm độ giống (searchScore). Gemini lỗi (mất mạng, hết quota) thì list rỗng

    # --- Bước 1: đổi câu tìm kiếm thành vector ---
    try:
        query_vector = convert_query_to_vector(text)
    except Exception as error:
        print(f"Tìm kiếm lỗi khi gọi Gemini embedding: {error}")
        return []

    # --- Bước 2: các sự kiện có vector gần câu tìm nhất ---
    match_list = find_nearest_events(query_vector, SEARCH_CANDIDATE_COUNT)

    # --- Bước 3: thông tin hiển thị của các sự kiện chưa kết thúc (giữ thứ tự điểm) ---
    score_by_id = {match.event_id: match.score for match in match_list}
    event_list = get_not_ended_events_by_ids([match.event_id for match in match_list])

    # --- Bước 4: bỏ sự kiện không liên quan: điểm thấp, hoặc kém xa sự kiện đứng đầu ---
    result_list = []
    if len(event_list) > 0:
        min_score = max(SEARCH_MIN_SCORE, score_by_id[event_list[0].id] - SEARCH_MAX_GAP)
        for event_item in event_list:
            if score_by_id[event_item.id] >= min_score and len(result_list) < top_k:
                event_item.searchScore = round(score_by_id[event_item.id], 5)
                result_list.append(event_item)
    return result_list
