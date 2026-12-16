# RecommendationService: gợi ý và tìm kiếm sự kiện (vector Gemini). Mỗi UC là 1 hàm:
#   get_feed_page      : UC "Xem gợi ý sự kiện" (GET /recommend/feed)        -> FeedResponse
#   search_events      : UC "Tìm kiếm sự kiện bằng mô tả" (GET /search)       -> SearchResponse
#   get_similar_events : sự kiện giống 1 sự kiện (GET /recommend/similar/{id}) -> RecommendResponse

# thư viện chuẩn Python: threading, time, uuid - khóa bộ nhớ tạm, giờ hiện tại, mã phiên
import threading
import time
import uuid

# thư viện chuẩn Python: re, unicodedata - tách chữ trong câu tìm kiếm, bỏ dấu tiếng Việt
import re
import unicodedata

# từ file: config.py - các con số của phần gợi ý
from config import (
    MIN_INTEREST_SCORE,
    HIDE_BELOW_SCORE,
    SESSION_CLOSE_MINUTES,
    BUY_MEMORY_DAYS,
    DAYS_TO_HALF_SCORE,
)

# từ file: repositories/interaction_score_repository.py - điểm yêu thích của 1 user (bảng user_event_scores)
from repositories.interaction_score_repository import get_user_event_scores

# từ file: repositories/recommendation_event_repository.py - thông tin hiển thị, sự kiện hot
from repositories.recommendation_event_repository import (
    get_not_ended_events_by_ids,
    find_hot_events,
)

# từ file: ai/event_vector_store.py - tìm trong kho vector sự kiện
from ai.event_vector_store import find_similar_events, find_nearest_events

# từ file: workers/interaction_log_queue.py - bỏ log vào hàng đợi
from workers.interaction_log_queue import add_log_to_queue

# từ file: dto/ - dữ liệu trả cho frontend, log gửi sang worker
from dto.recommendation_dto import EventItem, FeedResponse, SearchResponse, RecommendResponse
from dto.interaction_log_dto import ShowLog

# từ file: models/user_score_model.py - 1 dòng bảng user_event_scores
from models.user_score_model import UserEventScore

# ====== Hằng số chỉ dùng trong file này ======
FEED_PAGE_SIZE = 12  # mỗi part của mục "Gợi ý cho bạn" có 12 sự kiện
FEED_FAVORITE_COUNT = 6  # đứng đầu là tối đa 6 sự kiện user thích nhất (cũng là 6 sự kiện gốc)
FEED_MAX_EVENTS = 240  # 1 phiên xếp sẵn tối đa 240 sự kiện (20 part)
SECONDS_PER_DAY = 86400
HOT_MIN_DAYS = 1.0  # điểm hot = số vé đã bán / số ngày đã mở bán (ít nhất 1 ngày)
RELATED_CANDIDATE_COUNT = 100  # trang chi tiết: lấy 100 sự kiện giống nhất rồi bỏ cái đã kết thúc
# Chỉ coi là "giống" khi độ giống từ mức này. Đo trên sự kiện đang mở: 2 sự kiện cùng thể loại
# thường 0.81 - 0.84, khác thể loại thường dưới 0.79. Không có ngưỡng thì sự kiện nào cũng thành "giống"
SIMILAR_MIN_SCORE = 0.80
# Tìm kiếm: lấy các sự kiện gần câu tìm nhất (nhiều, vì còn bỏ sự kiện đã kết thúc và sai thành phố),
# rồi lọc bằng 2 ngưỡng, chọn bằng bộ câu TUNE trong e2e_test/embedding_models/open_event_queries.py:
# câu có sự kiện phù hợp thì sự kiện đứng đầu được từ 0.69, câu không liên quan cao nhất 0.634
SEARCH_CANDIDATE_COUNT = 300
SEARCH_MIN_SCORE = 0.67  # giữ sự kiện có điểm từ mức này trở lên
SEARCH_MAX_GAP = 0.06  # và không kém sự kiện đứng đầu quá mức này
# Cách người dùng gõ tên thành phố (không dấu) -> chữ có trong tên thành phố ở DB (không dấu)
CITY_BY_QUERY_WORD = {
    "ha noi": "ha noi",
    "da nang": "da nang",
    "da lat": "da lat",
    "nha trang": "nha trang",
    "can tho": "can tho",
    "hai phong": "hai phong",
    "ho chi minh": "ho chi minh",
    "sai gon": "ho chi minh",
    "hcm": "ho chi minh",
    "tphcm": "ho chi minh",
}

# Bộ nhớ tạm của mục "Gợi ý cho bạn": danh sách đã xếp sẵn của từng phiên.
# Khóa = "user_id:session_id" (người khác có lấy được session_id cũng không đọc được).
# Phiên không dùng quá SESSION_CLOSE_MINUTES phút thì bị xóa.
feed_event_list_by_key: dict[str, list[EventItem]] = {}
feed_last_used_by_key: dict[str, float] = {}
feed_lock = threading.Lock()


def get_score_value(event_score: UserEventScore) -> float:
    # Dùng để xếp danh sách điểm: xếp theo điểm (value)
    return event_score["value"]


def remove_accents(text: str) -> str:
    # "Đà Nẵng!" -> "da nang": chữ thường, bỏ dấu, chỉ giữ chữ và số, cách nhau 1 dấu cách
    # hàm thư viện unicodedata: tách dấu ra khỏi chữ cái, rồi bỏ các dấu (không phải ASCII)
    split_text: str = unicodedata.normalize("NFD", text.lower().replace("đ", "d"))
    ascii_text: str = split_text.encode("ascii", "ignore").decode()
    return " ".join(re.findall(r"[a-z0-9]+", ascii_text))


def find_query_city_list(query_text: str) -> list[str]:
    # Các thành phố được nhắc tới trong câu tìm (không dấu). Không nhắc thì list rỗng
    plain_query: str = " " + remove_accents(query_text) + " "
    city_list: list[str] = []
    query_word: str
    for query_word in CITY_BY_QUERY_WORD:
        if " " + query_word + " " in plain_query:
            city_list.append(CITY_BY_QUERY_WORD[query_word])
    return city_list


def has_all_query_words(event_item: EventItem, query_text: str) -> bool:
    # Tên + mô tả sự kiện có đủ MỌI từ (giữ dấu) trong câu tìm không
    event_word_list: list[str] = re.findall(
        r"\w+", (event_item.name + " " + (event_item.description or "")).lower()
    )
    query_word_list: list[str] = re.findall(r"\w+", query_text.lower())
    query_word: str
    for query_word in query_word_list:
        if query_word not in event_word_list:
            return False
    return len(query_word_list) > 0


def keep_similar_events(score_by_event_id: dict[int, float]) -> dict[int, float]:
    # Bỏ các sự kiện chưa đủ giống (dưới SIMILAR_MIN_SCORE), giữ thứ tự
    kept_score_by_event_id: dict[int, float] = {}
    event_id: int
    for event_id in score_by_event_id:
        if score_by_event_id[event_id] >= SIMILAR_MIN_SCORE:
            kept_score_by_event_id[event_id] = score_by_event_id[event_id]
    return kept_score_by_event_id


def create_session(
    user_id: int,
    shown_event_list: list[EventItem],
    session_id: str,
    page_number: int,
    session_kind: str,
) -> str:
    # Ghi lại những sự kiện vừa cho user xem (log SHOW gửi sang worker qua hàng đợi).
    # Sau SESSION_CLOSE_MINUTES phút, worker trừ điểm card bị lướt qua, cộng điểm card được bấm.
    #   session_id rỗng thì tạo mã mới. kind: FEED / RECOMMEND / SEARCH
    # Trả về: mã phiên ("" nếu khách chưa đăng nhập hoặc hàng đợi đầy)
    if user_id <= 0:
        return ""
    if len(shown_event_list) == 0:
        return session_id
    if session_id == "":
        session_id = uuid.uuid4().hex

    shown_event_id_list: list[int] = []
    event_item: EventItem
    for event_item in shown_event_list:
        shown_event_id_list.append(event_item.id)
    show_log: ShowLog = ShowLog(
        user_id=user_id,
        action="SHOW",
        session_id=session_id,
        shown_event_ids=shown_event_id_list,
        page=page_number,
        kind=session_kind,
        time=time.time(),
    )
    is_queue_accepted: bool = add_log_to_queue(show_log)
    if is_queue_accepted == False:
        return ""
    return session_id


# ================= UC: XEM GỢI Ý SỰ KIỆN =================


def get_feed_page(user_id: int, session_id: str, part_number: int) -> FeedResponse:
    # 1 part (12 sự kiện) của mục "Gợi ý cho bạn" ở trang chủ.
    #   part_number = 0: mở phiên mới, xếp sẵn cả danh sách gợi ý của phiên
    #   part_number > 0 (bấm "Xem thêm"): lấy tiếp 12 sự kiện trong danh sách đã xếp
    now_time: float = time.time()

    # --- Bước 1: bấm "Xem thêm" thì lấy danh sách đã xếp của phiên (dọn luôn phiên quá hạn) ---
    feed_event_list: list[EventItem] | None = None
    feed_key: str
    if session_id != "" and part_number > 0:
        with feed_lock:
            old_key: str
            for old_key in list(feed_last_used_by_key.keys()):
                if now_time - feed_last_used_by_key[old_key] > SESSION_CLOSE_MINUTES * 60:
                    del feed_last_used_by_key[old_key]
                    del feed_event_list_by_key[old_key]
            feed_key = str(user_id) + ":" + session_id
            if feed_key in feed_event_list_by_key:
                feed_event_list = feed_event_list_by_key[feed_key]

    # --- Bước 2: chưa có (mở trang chủ, hoặc phiên đã hết hạn) thì mở phiên mới ---
    if feed_event_list is None:
        session_id = uuid.uuid4().hex
        part_number = 0

        # 2a. Điểm yêu thích của user (bảng user_event_scores). Khách chưa đăng nhập thì không có.
        #     Điểm giảm dần theo ngày: cứ DAYS_TO_HALF_SCORE ngày thì còn một nửa
        #     (ghi điểm bây giờ đè lên value của dòng vừa đọc, không lưu lại DB), rồi xếp điểm cao trước
        score_list: list[UserEventScore] = []
        if user_id > 0:
            score_list = get_user_event_scores(user_id)
        event_score: UserEventScore
        for event_score in score_list:
            passed_days: float = (now_time - event_score["time"]) / SECONDS_PER_DAY
            if passed_days > 0:
                event_score["value"] = event_score["value"] * 0.5 ** (
                    passed_days / DAYS_TO_HALF_SCORE
                )
        score_list.sort(key=get_score_value, reverse=True)

        # 2b. Chia ra 3 nhóm:
        #     - ẩn: điểm âm rõ (hay bị lướt qua) hoặc đã mua vé -> không gợi ý lại
        #     - yêu thích (tối đa 6): điểm từ MIN_INTEREST_SCORE trở lên
        #     - gốc (tối đa 6) để tìm sự kiện giống: sự kiện yêu thích, hoặc mới mua vé.
        #       Trọng số = điểm / điểm cao nhất; mới mua vé thì trọng số 1.0 (thích rõ nhất)
        highest_score: float = 1.0
        if len(score_list) > 0:
            if score_list[0]["value"] > 0:
                highest_score = score_list[0]["value"]

        hidden_event_id_list: list[int] = []  # không gợi ý lại
        favorite_score_by_event_id: dict[int, float] = {}  # {id sự kiện: điểm yêu thích}
        seed_event_id_list: list[int] = []  # sự kiện gốc để tìm sự kiện giống
        seed_weight_list: list[float] = []  # trọng số của từng sự kiện gốc
        event_id: int
        for event_score in score_list:
            event_id = event_score["event_id"]
            current_score: float = event_score["value"]

            is_bought: bool = False
            if "bought" in event_score:
                if event_score["bought"] == True:
                    is_bought = True

            is_recently_bought: bool = False
            if "bought_time" in event_score:
                bought_passed_days: float = (
                    now_time - event_score["bought_time"]
                ) / SECONDS_PER_DAY
                if bought_passed_days < BUY_MEMORY_DAYS:
                    is_recently_bought = True

            if current_score < HIDE_BELOW_SCORE or is_bought:
                hidden_event_id_list.append(event_id)
            elif current_score >= MIN_INTEREST_SCORE:
                if len(favorite_score_by_event_id) < FEED_FAVORITE_COUNT:
                    favorite_score_by_event_id[event_id] = current_score

            if len(seed_event_id_list) < FEED_FAVORITE_COUNT:
                if is_recently_bought:
                    seed_event_id_list.append(event_id)
                    seed_weight_list.append(1.0)
                elif current_score >= MIN_INTEREST_SCORE:
                    seed_event_id_list.append(event_id)
                    seed_weight_list.append(current_score / highest_score)

        # 2c. Sự kiện giống các sự kiện gốc (kho vector): {id sự kiện: độ giống}
        similar_score_by_event_id: dict[int, float] = keep_similar_events(
            find_similar_events(seed_event_id_list, seed_weight_list)
        )

        # 2d. Sự kiện hot / sắp diễn ra để lấp chỗ trống: {id sự kiện: điểm hot}
        hot_score_by_event_id: dict[int, float] = find_hot_events(
            hidden_event_id_list, HOT_MIN_DAYS, FEED_MAX_EVENTS
        )

        # 2e. Ghép thứ tự: yêu thích, rồi giống, rồi hot. Bỏ sự kiện bị ẩn và sự kiện đã lấy
        feed_event_id_list: list[int] = []
        for event_id in favorite_score_by_event_id:
            feed_event_id_list.append(event_id)
        for event_id in similar_score_by_event_id:
            if event_id not in hidden_event_id_list and event_id not in feed_event_id_list:
                feed_event_id_list.append(event_id)
        for event_id in hot_score_by_event_id:
            if event_id not in feed_event_id_list:
                feed_event_id_list.append(event_id)

        # 2f. Thông tin hiển thị của các sự kiện chưa kết thúc (EventItem), giữ đúng thứ tự.
        #     Ghi thêm nguồn và điểm để frontend biết vì sao sự kiện được gợi ý
        feed_event_list = []
        event_item: EventItem
        for event_item in get_not_ended_events_by_ids(feed_event_id_list):
            if len(feed_event_list) >= FEED_MAX_EVENTS:
                break
            if event_item.id in favorite_score_by_event_id:
                event_item.feedSource = "favorite"
                event_item.interestScore = round(favorite_score_by_event_id[event_item.id], 5)
            elif event_item.id in similar_score_by_event_id:
                event_item.feedSource = "similar"
                event_item.relatedScore = round(similar_score_by_event_id[event_item.id], 5)
            elif hot_score_by_event_id[event_item.id] > 0:
                event_item.feedSource = "hot"
                event_item.hotScore = round(hot_score_by_event_id[event_item.id], 5)
            else:
                event_item.feedSource = "upcoming"
            feed_event_list.append(event_item)

    # --- Bước 3: lưu danh sách của phiên, cắt ra 12 sự kiện của part được xin ---
    feed_key = str(user_id) + ":" + session_id
    with feed_lock:
        feed_event_list_by_key[feed_key] = feed_event_list
        feed_last_used_by_key[feed_key] = now_time
    start_position: int = part_number * FEED_PAGE_SIZE
    end_position: int = start_position + FEED_PAGE_SIZE
    part_event_list: list[EventItem] = feed_event_list[start_position:end_position]
    has_more: bool = False
    if end_position < len(feed_event_list):
        has_more = True

    # --- Bước 4: ghi log các sự kiện vừa cho xem, trả về FeedResponse ---
    create_session(user_id, part_event_list, session_id, part_number, "FEED")
    return FeedResponse(
        user_id=user_id,
        session_id=session_id,
        part=part_number,
        has_more=has_more,
        event_list=part_event_list,
    )


# ================= UC: TÌM KIẾM SỰ KIỆN BẰNG MÔ TẢ =================


def search_events(user_id: int, query_text: str, result_limit: int) -> SearchResponse:
    # Tìm sự kiện CHƯA KẾT THÚC theo nghĩa câu người dùng gõ:
    # "nhạc sống cuối tuần" vẫn ra "live concert" dù không trùng chữ nào.
    # Gemini lỗi (mất mạng, hết lượt) thì kết quả rỗng

    # --- Bước 1: sự kiện gần câu tìm nhất (kho vector): {id sự kiện: độ giống} ---
    score_by_event_id: dict[int, float] = find_nearest_events(query_text, SEARCH_CANDIDATE_COUNT)

    # --- Bước 2: thông tin hiển thị của các sự kiện chưa kết thúc (EventItem), giữ thứ tự ---
    event_id_list: list[int] = []
    event_id: int
    for event_id in score_by_event_id:
        event_id_list.append(event_id)
    not_ended_event_list: list[EventItem] = []
    query_city_list: list[str] = find_query_city_list(query_text)
    event_item: EventItem
    for event_item in get_not_ended_events_by_ids(event_id_list):
        # Câu tìm có tên thành phố ("thể thao ở Đà Nẵng") thì chỉ giữ sự kiện ở thành phố đó
        is_right_city: bool = len(query_city_list) == 0
        city_name: str
        for city_name in query_city_list:
            if city_name in remove_accents(event_item.city or ""):
                is_right_city = True
        if is_right_city:
            not_ended_event_list.append(event_item)

    # --- Bước 3: bỏ sự kiện không liên quan: điểm thấp, hoặc kém xa sự kiện đứng đầu ---
    result_event_list: list[EventItem] = []
    if len(not_ended_event_list) > 0:
        min_score: float = score_by_event_id[not_ended_event_list[0].id] - SEARCH_MAX_GAP
        if min_score < SEARCH_MIN_SCORE:
            min_score = SEARCH_MIN_SCORE
        for event_item in not_ended_event_list:
            if len(result_event_list) >= result_limit:
                break
            if score_by_event_id[event_item.id] >= min_score:
                event_item.searchScore = round(score_by_event_id[event_item.id], 5)
                result_event_list.append(event_item)

    # --- Bước 3b: không sự kiện nào đủ điểm (thường là từ chuyên môn: "kubernetes docker")
    # thì lấy sự kiện có đủ mọi từ của câu tìm ---
    if len(result_event_list) == 0:
        for event_item in not_ended_event_list:
            if len(result_event_list) < result_limit and has_all_query_words(event_item, query_text):
                event_item.searchScore = round(score_by_event_id[event_item.id], 5)
                result_event_list.append(event_item)

    # --- Bước 4: ghi log phiên tìm kiếm (bấm vào kết quả được cộng điểm), trả về SearchResponse ---
    session_id: str = create_session(user_id, result_event_list, "", 0, "SEARCH")
    return SearchResponse(
        query=query_text,
        session_id=session_id,
        event_list=result_event_list,
    )


# ================= SỰ KIỆN GIỐNG 1 SỰ KIỆN (trang chi tiết) =================


def get_similar_events(user_id: int, event_id: int, result_limit: int) -> RecommendResponse:
    # Mục "Có thể bạn cũng thích" ở trang chi tiết. Sự kiện chưa có vector thì danh sách rỗng
    score_by_event_id: dict[int, float] = keep_similar_events(
        find_similar_events([event_id], [1.0])
    )
    candidate_event_id_list: list[int] = []
    similar_event_id: int
    for similar_event_id in score_by_event_id:
        if len(candidate_event_id_list) >= RELATED_CANDIDATE_COUNT:
            break
        candidate_event_id_list.append(similar_event_id)

    result_event_list: list[EventItem] = []
    event_item: EventItem
    for event_item in get_not_ended_events_by_ids(candidate_event_id_list):
        if len(result_event_list) >= result_limit:
            break
        event_item.similarity = round(score_by_event_id[event_item.id], 5)
        result_event_list.append(event_item)

    session_id: str = create_session(user_id, result_event_list, "", 0, "RECOMMEND")
    return RecommendResponse(
        user_id=user_id,
        session_id=session_id,
        event_list=result_event_list,
    )
