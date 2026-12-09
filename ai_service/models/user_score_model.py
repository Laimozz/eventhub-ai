# Bảng điểm yêu thích (1 lớp = 1 bảng):
#   UserEventScore -> bảng user_event_scores (1 dòng = điểm của 1 user với 1 sự kiện)
#   UserScoreState -> bảng user_score_states (1 dòng = 1 user), kèm luôn các dòng điểm
#                     của user đó trong "scores" để worker tính 1 lần cho cả user
#   RecommendationSession    -> 1 phần tử trong cột JSONB user_score_states.sessions
# Tên trường khác tên cột ở 2 chỗ: value = cột score_value, time = cột score_time.
# Công thức điểm: services/interaction_score_service.py và docs/CONG_THUC_DIEM_YEU_THICH.md
#
# Ví dụ UserScoreState của user 5:
#   {
#     "user_id": 5,
#     "last_batch_name": "batch_1764393600123456789.batch",
#     "scores": {
#       "34": {"event_id": 34, "value": 4.2, "time": 1764393600.5, "bought": true,
#              "bought_time": 1764393600.5},
#       "12": {"event_id": 12, "value": 2.5, "time": 1764390000.1, "bought": false,
#              "view_window_start": 1764390000.1, "view_window_best": 2.5}
#     },
#     "sessions": {
#       "634a348e...": {"time": 1764393000.0, "shown": [12, 34, 7], "pages": [0, 0, 1],
#                       "clicked": [34], "kind": "RECOMMEND"}
#     }
#   }
#
# Dùng TypedDict (dict có khai báo trường) cho nhanh: worker tính hàng nghìn log mỗi giây,
# và dict ghi ra JSON / đọc lại được ngay.

# thư viện chuẩn Python: typing - TypedDict khai báo dict có những trường nào, kiểu gì
from typing import TypedDict


class UserEventScore(TypedDict, total=False):
    # 1 dòng bảng user_event_scores: điểm của user với 1 sự kiện.
    # total=False: không phải sự kiện nào cũng có đủ các trường (chưa mua thì không có bought_time)
    event_id: int  # sự kiện được chấm điểm
    value: float  # điểm tại thời điểm "time" (điểm bây giờ = value giảm dần theo số ngày đã qua)
    time: float  # lúc lưu điểm value
    bought: bool  # user đã mua vé sự kiện này chưa
    bought_time: float  # lúc mua (để biết "mới mua trong BUY_MEMORY_DAYS ngày")
    view_window_start: float  # chống F5: lần xem đầu tiên trong khoảng VIEW_REPEAT_MINUTES phút
    view_window_best: float  # chống F5: điểm cao nhất của 1 lần xem trong khoảng đó


class RecommendationSession(TypedDict, total=False):
    # 1 phiên đang mở (tạo từ ShowLog), chờ tới lúc đóng để đổi điểm (xem get_session_score_changes).
    # Phiên cũ lưu trước khi có "pages", "kind" vẫn đọc được (coi là phiên gợi ý 1 trang)
    time: float  # lúc tải trang gần nhất của phiên (đóng phiên sau SESSION_CLOSE_MINUTES phút)
    shown: list[int]  # các sự kiện đã cho xem, theo thứ tự card (nối tiếp qua các trang)
    pages: list[int]  # part của từng card trong "shown" (part đầu là 0)
    clicked: list[int]  # các sự kiện user đã bấm vào (được cộng phần điểm card bị lướt qua mất đi)
    kind: str  # FEED (mục "Gợi ý cho bạn") / RECOMMEND (mục gợi ý khác) / SEARCH (tìm kiếm)
    close_at: float  # phiên FEED: user đã mở phiên FEED mới -> đóng phiên này lúc close_at
    bonus: list[int]  # phiên SEARCH: các sự kiện đã được cộng điểm thưởng tìm kiếm


class UserScoreState(TypedDict):
    # 1 dòng bảng user_score_states, kèm các dòng user_event_scores của user đó
    user_id: int
    # file lô cuối cùng đã tính (worker chạy lại file lô cũ thì bỏ qua, không cộng điểm 2 lần)
    last_batch_name: str
    scores: dict[str, UserEventScore]  # khóa là event_id dạng chuỗi
    sessions: dict[str, RecommendationSession]  # khóa là session_id
