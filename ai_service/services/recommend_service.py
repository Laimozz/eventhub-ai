# RecommendationService: nghiệp vụ gợi ý và tìm kiếm sự kiện (chỉ dùng vector Gemini).
# Mỗi UC là 1 hàm lớn, trả về đúng DTO mà API trả cho frontend:
#   get_feed_page      : UC "Xem gợi ý sự kiện" (GET /recommend/feed)        -> FeedResponse
#   search_events      : UC "Tìm kiếm sự kiện bằng mô tả" (GET /search)       -> SearchResponse
#   get_similar_events : sự kiện giống 1 sự kiện (GET /recommend/similar/{id}) -> RecommendResponse
#
# Trong mỗi hàm lớn, mỗi bước gọi 1 lớp và nhận về lớp thực thể (models/):
#   InteractionScoreRepository.get_user_event_scores      -> list UserEventScore (điểm yêu thích)
#   EventVectorStore.find_similar_events                  -> list EventMatch (sự kiện giống)
#   EventVectorStore.find_nearest_events                  -> list EventMatch (sự kiện gần câu tìm)
#   RecommendationEventRepository.find_hot_events         -> list EventMatch (sự kiện hot)
#   RecommendationEventRepository.get_not_ended_events_by_ids -> list EventItem (để hiển thị)

# thư viện chuẩn Python: threading, time, uuid - khóa bộ nhớ tạm, giờ hiện tại, mã phiên
import threading
import time
import uuid

# từ file: config.py - các con số của phần gợi ý
from config import (
    MIN_INTEREST_SCORE,
    HIDE_BELOW_SCORE,
    SESSION_CLOSE_MINUTES,
    BUY_MEMORY_DAYS,
    DAYS_TO_HALF_SCORE,
)

# từ file: repositories/score_repository.py - điểm yêu thích của 1 user
from repositories.score_repository import get_user_event_scores

# từ file: repositories/event_repository.py - thông tin hiển thị, sự kiện hot
from repositories.event_repository import get_not_ended_events_by_ids, find_hot_events

# từ file: ai/vector_store.py - tìm trong kho vector sự kiện
from ai.vector_store import find_similar_events, find_nearest_events

# từ file: workers/log_queue.py - bỏ log vào hàng đợi
from workers.log_queue import add_log_to_queue

# từ file: models/ - lớp thực thể
from models.event_model import EventItem, EventMatch, FeedSession
from models.score_model import UserEventScore
from models.log_model import ShowLog

# từ file: dto/recommend_dto.py - dữ liệu trả cho frontend
from dto.recommend_dto import FeedResponse, SearchResponse, RecommendResponse

# ====== Hằng số chỉ dùng trong file này ======
# Mục "Gợi ý cho bạn": mỗi part (1 lần hiện) FEED_PAGE_SIZE = 12 sự kiện.
#   Đứng đầu là tối đa FEED_FAVORITE_COUNT = 6 sự kiện user thích nhất, tiếp theo là các sự kiện
#   giống chúng, cuối cùng là sự kiện hot / sắp diễn ra.
#   Bấm "Xem thêm" thì lấy 12 sự kiện tiếp theo của danh sách đã xếp sẵn lúc mở phiên.
FEED_PAGE_SIZE = 12
FEED_FAVORITE_COUNT = 6
FEED_MAX_EVENTS = 240  # 1 phiên giữ tối đa 240 sự kiện (20 part)
SECONDS_PER_DAY = 86400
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
feed_session_by_id: dict[str, FeedSession] = {}
feed_session_lock = threading.Lock()


def get_score_value(event_score: UserEventScore) -> float:
    # Dùng để xếp danh sách điểm: xếp theo điểm (value)
    return event_score["value"]


def create_session(user_id, shown_event_list, session_id, page, kind):
    # Ghi lại những sự kiện vừa cho user xem (log SHOW, đi qua hàng đợi, không ghi DB).
    #   session_id rỗng: mở phiên mới. Có sẵn (bấm "Xem thêm"): thêm trang `page` vào phiên đó
    #   kind: FEED (mục "Gợi ý cho bạn") / RECOMMEND (mục gợi ý khác) / SEARCH (tìm kiếm)
    # Sau SESSION_CLOSE_MINUTES phút, worker trừ điểm card bị lướt qua, cộng điểm card được bấm.
    # Trả về: mã phiên ("" nếu khách chưa đăng nhập hoặc hàng đợi đầy)
    if user_id <= 0:
        return ""
    if len(shown_event_list) == 0:
        return session_id

    shown_event_id_list = []
    for event_item in shown_event_list:
        shown_event_id_list.append(event_item.id)

    if session_id == "":
        # hàm thư viện uuid: tạo mã ngẫu nhiên không trùng, lấy dạng chuỗi 32 ký tự
        session_id = uuid.uuid4().hex
    show_log = ShowLog(
        user_id=user_id,
        action="SHOW",
        session_id=session_id,
        shown_event_ids=shown_event_id_list,
        page=page,
        kind=kind,
        time=time.time(),
    )
    # Hàng đợi đầy thì vẫn trả gợi ý cho user, chỉ là phiên này không được tính điểm
    queue_accepted = add_log_to_queue(show_log)
    if queue_accepted == False:
        return ""
    return session_id


# ================= UC: XEM GỢI Ý SỰ KIỆN =================


def get_feed_page(user_id: int, session_id: str, part_number: int) -> FeedResponse:
    # 1 part (12 sự kiện) của mục "Gợi ý cho bạn" ở trang chủ.
    #   part_number = 0 (hoặc phiên đã hết hạn): mở phiên mới, xếp sẵn cả danh sách gợi ý
    #   part_number = n: lấy 12 sự kiện thứ n của danh sách đã xếp
    # Nhận: user_id (0 = khách chưa đăng nhập), mã phiên đang xem, số thứ tự part
    # Trả về: FeedResponse
    now_time = time.time()

    # --- Bước 1: bấm "Xem thêm" thì lấy phiên đang có trong bộ nhớ tạm
    #     (dọn luôn các phiên quá hạn; phiên của người khác thì không dùng) ---
    feed_session: FeedSession | None = None
    if session_id != "" and part_number > 0:
        with feed_session_lock:
            for old_session_id in list(feed_session_by_id.keys()):
                old_session = feed_session_by_id[old_session_id]
                if now_time - old_session.time > SESSION_CLOSE_MINUTES * 60:
                    del feed_session_by_id[old_session_id]
            if session_id in feed_session_by_id:
                feed_session = feed_session_by_id[session_id]
        if feed_session is not None:
            if feed_session.user_id != user_id:
                feed_session = None

    # --- Bước 2: chưa có phiên thì mở phiên mới, xếp sẵn cả danh sách gợi ý ---
    if feed_session is None:
        session_id = uuid.uuid4().hex
        part_number = 0

        # 2a. Điểm yêu thích của user (UserEventScore). Khách chưa đăng nhập thì không có.
        #     Điểm giảm dần theo ngày: cứ DAYS_TO_HALF_SCORE ngày thì còn một nửa.
        #     Tính điểm bây giờ vào bản sao, không sửa dữ liệu đọc được
        saved_score_list: list[UserEventScore] = []
        if user_id > 0:
            saved_score_list = get_user_event_scores(user_id)
        score_list: list[UserEventScore] = []
        for saved_score in saved_score_list:
            current_score = UserEventScore(saved_score)
            passed_days = (now_time - saved_score["time"]) / SECONDS_PER_DAY
            if passed_days > 0:
                current_score["value"] = saved_score["value"] * 0.5 ** (passed_days / DAYS_TO_HALF_SCORE)
            score_list.append(current_score)
        score_list.sort(key=get_score_value, reverse=True)

        # 2b. Chia điểm ra 3 nhóm:
        #     - sự kiện bị ẩn: điểm âm rõ (hay bị lướt qua) hoặc đã mua vé -> không gợi ý lại
        #     - sự kiện yêu thích (tối đa 6): điểm từ MIN_INTEREST_SCORE trở lên
        #     - sự kiện gốc (tối đa 6) để tìm sự kiện giống: sự kiện yêu thích, hoặc mới mua vé.
        #       Trọng số = điểm / điểm cao nhất, mới mua vé thì trọng số 1.0 (thích rõ nhất)
        highest_score = 1.0
        if len(score_list) > 0:
            if score_list[0]["value"] > 0:
                highest_score = score_list[0]["value"]

        hidden_event_id_list: list[int] = []
        favorite_match_list: list[EventMatch] = []
        seed_event_id_list: list[int] = []
        seed_weight_list: list[float] = []
        for event_score in score_list:
            event_id = event_score["event_id"]
            score_value = event_score["value"]

            already_bought = False
            if "bought" in event_score:
                if event_score["bought"] == True:
                    already_bought = True

            recently_bought = False
            if "bought_time" in event_score:
                days_since_bought = (now_time - event_score["bought_time"]) / SECONDS_PER_DAY
                if days_since_bought < BUY_MEMORY_DAYS:
                    recently_bought = True

            if score_value < HIDE_BELOW_SCORE or already_bought:
                hidden_event_id_list.append(event_id)
            elif score_value >= MIN_INTEREST_SCORE:
                if len(favorite_match_list) < FEED_FAVORITE_COUNT:
                    favorite_match = EventMatch(event_id=event_id, score=score_value, source="favorite")
                    favorite_match_list.append(favorite_match)

            if len(seed_event_id_list) < FEED_FAVORITE_COUNT:
                if recently_bought:
                    seed_event_id_list.append(event_id)
                    seed_weight_list.append(1.0)
                elif score_value >= MIN_INTEREST_SCORE:
                    seed_event_id_list.append(event_id)
                    seed_weight_list.append(score_value / highest_score)

        # 2c. Sự kiện giống các sự kiện gốc (EventMatch, tìm trong kho vector Gemini)
        similar_match_list = find_similar_events(seed_event_id_list, seed_weight_list)

        # 2d. Sự kiện hot / sắp diễn ra (EventMatch) để lấp chỗ trống
        hot_match_list = find_hot_events(hidden_event_id_list, HOT_MIN_DAYS, FEED_MAX_EVENTS)

        # 2e. Ghép thành 1 danh sách: yêu thích trước, rồi giống, rồi hot.
        #     used_event_id_set nhớ các id đã lấy hoặc bị ẩn, để không lấy trùng
        all_match_list = favorite_match_list + similar_match_list + hot_match_list
        feed_event_id_list: list[int] = []
        match_by_event_id: dict[int, EventMatch] = {}
        used_event_id_set: set[int] = set(hidden_event_id_list)
        for match in all_match_list:
            if match.event_id in used_event_id_set:
                continue
            feed_event_id_list.append(match.event_id)
            match_by_event_id[match.event_id] = match
            used_event_id_set.add(match.event_id)

        # 2f. Thông tin hiển thị (EventItem) của các sự kiện chưa kết thúc, giữ đúng thứ tự.
        #     Gắn thêm nguồn và điểm để frontend biết vì sao sự kiện được gợi ý
        not_ended_event_list = get_not_ended_events_by_ids(feed_event_id_list)
        feed_event_list: list[EventItem] = []
        for event_item in not_ended_event_list:
            if len(feed_event_list) >= FEED_MAX_EVENTS:
                break
            match = match_by_event_id[event_item.id]
            event_item.feedSource = match.source
            if match.source == "favorite":
                event_item.interestScore = round(match.score, 5)
            elif match.source == "similar":
                event_item.relatedScore = round(match.score, 5)
            elif match.source == "hot":
                event_item.hotScore = round(match.score, 5)
            feed_event_list.append(event_item)

        feed_session = FeedSession(user_id=user_id, time=now_time, event_list=feed_event_list)

    # --- Bước 3: lưu lại phiên (tính lại giờ hết hạn), cắt ra 12 sự kiện của part được xin ---
    feed_session.time = now_time
    with feed_session_lock:
        feed_session_by_id[session_id] = feed_session

    start_position = part_number * FEED_PAGE_SIZE
    end_position = start_position + FEED_PAGE_SIZE
    part_event_list = feed_session.event_list[start_position:end_position]
    has_more = False
    if end_position < len(feed_session.event_list):
        has_more = True

    # --- Bước 4: ghi lại các sự kiện vừa cho user xem (log SHOW), đóng gói FeedResponse ---
    create_session(user_id, part_event_list, session_id, part_number, "FEED")
    return FeedResponse(
        user_id=user_id,
        session_id=session_id,
        part=part_number,
        has_more=has_more,
        event_list=part_event_list,
    )


# ================= UC: TÌM KIẾM SỰ KIỆN BẰNG MÔ TẢ =================


def search_events(user_id: int, query_text: str, top_k: int) -> SearchResponse:
    # Tìm sự kiện CHƯA KẾT THÚC theo nghĩa của câu người dùng gõ (vector Gemini):
    # "nhạc sống cuối tuần" vẫn ra "live concert" dù không trùng chữ nào.
    # Nhận: user_id (0 = khách), câu tìm kiếm, số kết quả tối đa
    # Trả về: SearchResponse (Gemini lỗi: mất mạng, hết lượt... thì danh sách rỗng)

    # --- Bước 1: các sự kiện có vector gần câu tìm nhất (EventMatch).
    #     Kho vector tự nhờ Gemini đổi câu tìm kiếm thành vector ---
    nearest_match_list = find_nearest_events(query_text, SEARCH_CANDIDATE_COUNT)
    score_by_event_id: dict[int, float] = {}
    nearest_event_id_list: list[int] = []
    for match in nearest_match_list:
        score_by_event_id[match.event_id] = match.score
        nearest_event_id_list.append(match.event_id)

    # --- Bước 2: thông tin hiển thị (EventItem) của các sự kiện chưa kết thúc, giữ thứ tự điểm ---
    not_ended_event_list = get_not_ended_events_by_ids(nearest_event_id_list)

    # --- Bước 3: bỏ sự kiện không liên quan: điểm thấp, hoặc kém xa sự kiện đứng đầu ---
    result_event_list: list[EventItem] = []
    if len(not_ended_event_list) > 0:
        top_score = score_by_event_id[not_ended_event_list[0].id]
        min_score = top_score - SEARCH_MAX_GAP
        if min_score < SEARCH_MIN_SCORE:
            min_score = SEARCH_MIN_SCORE
        for event_item in not_ended_event_list:
            if len(result_event_list) >= top_k:
                break
            event_score = score_by_event_id[event_item.id]
            if event_score >= min_score:
                event_item.searchScore = round(event_score, 5)
                result_event_list.append(event_item)

    # --- Bước 4: user đã đăng nhập thì mở phiên tìm kiếm (bấm vào kết quả được cộng điểm
    #     thưởng), đóng gói SearchResponse ---
    session_id = create_session(user_id, result_event_list, "", 0, "SEARCH")
    return SearchResponse(query=query_text, session_id=session_id, event_list=result_event_list)


# ================= SỰ KIỆN GIỐNG 1 SỰ KIỆN (trang chi tiết) =================


def get_similar_events(user_id: int, event_id: int, top_k: int) -> RecommendResponse:
    # Mục "Có thể bạn cũng thích" ở trang chi tiết sự kiện.
    # Sự kiện chưa có vector (vừa tạo) thì danh sách rỗng
    similar_match_list = find_similar_events([event_id], [1.0])
    score_by_event_id: dict[int, float] = {}
    candidate_event_id_list: list[int] = []
    for match in similar_match_list:
        if len(candidate_event_id_list) >= RELATED_CANDIDATE_COUNT:
            break
        score_by_event_id[match.event_id] = match.score
        candidate_event_id_list.append(match.event_id)

    not_ended_event_list = get_not_ended_events_by_ids(candidate_event_id_list)
    result_event_list: list[EventItem] = []
    for event_item in not_ended_event_list:
        if len(result_event_list) >= top_k:
            break
        event_item.similarity = round(score_by_event_id[event_item.id], 5)
        result_event_list.append(event_item)

    session_id = create_session(user_id, result_event_list, "", 0, "RECOMMEND")
    return RecommendResponse(user_id=user_id, session_id=session_id, event_list=result_event_list)
