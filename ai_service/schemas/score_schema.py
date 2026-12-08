# Cấu trúc điểm yêu thích của 1 user khi nằm trên RAM.
# Worker tính điểm (workers/worker.py), API gợi ý đọc điểm (services/recommend_service.py).
# Công thức điểm: services/score_service.py và docs/CONG_THUC_DIEM_YEU_THICH.md
#
# Điểm được lưu trong PostgreSQL (repositories/score_repository.py), ứng với class như sau:
#   UserScoreData.scores       -> bảng user_event_scores (mỗi ScoreItem là 1 dòng)
#   UserScoreData.last_batch_name, UserScoreData.sessions
#                              -> bảng user_score_states (mỗi user 1 dòng)
#
# Ví dụ điểm của user 5 trên RAM:
#   {
#     "user_id": 5,
#     "last_batch_name": "batch_1764393600123456789.batch",
#     "scores": {
#       "34": {"value": 4.2, "time": 1764393600.5, "bought": true, "bought_time": 1764393600.5},
#       "12": {"value": 2.5, "time": 1764390000.1, "bought": false,
#              "view_window_start": 1764390000.1, "view_window_best": 2.5}
#     },
#     "sessions": {
#       "634a348e...": {"time": 1764393000.0, "shown": [12, 34, 7], "pages": [0, 0, 1],
#                       "clicked": [34], "kind": "RECOMMEND"}
#     }
#   }
#
# Dùng TypedDict (dict có khai báo trường), lý do giống schemas/log_schema.py.

# thư viện chuẩn Python: typing - TypedDict khai báo dict có những trường nào, kiểu gì
from typing import TypedDict


class ScoreItem(TypedDict, total=False):
    # Điểm của user với 1 sự kiện (1 dòng trong bảng user_event_scores).
    # total=False: không phải sự kiện nào cũng có đủ các trường (chưa mua thì không có bought_time)
    value: float  # điểm tại thời điểm "time" (điểm bây giờ = value giảm dần theo số ngày đã qua)
    time: float  # lúc lưu điểm value
    bought: bool  # user đã mua vé sự kiện này chưa
    bought_time: float  # lúc mua (để biết "mới mua trong BUY_MEMORY_DAYS ngày")
    view_window_start: float  # chống F5: lần xem đầu tiên trong khoảng VIEW_REPEAT_MINUTES phút
    view_window_best: float  # chống F5: điểm cao nhất của 1 lần xem trong khoảng đó


class ViewScoreResult(TypedDict):
    # Kết quả chống F5 cho 1 lần xem (hàm get_view_score_to_add trong services/score_service.py).
    # Không lưu vào DB, chỉ dùng để truyền kết quả giữa 2 hàm
    score_to_add: float  # số điểm cần cộng lần này (0 nếu xem không lâu hơn lần tốt nhất)
    window_start: float  # giá trị mới cho ScoreItem.view_window_start
    window_best: float  # giá trị mới cho ScoreItem.view_window_best


class SessionData(TypedDict, total=False):
    # 1 phiên đang mở (tạo từ ShowLog), chờ tới lúc đóng để đổi điểm (xem get_session_score_changes).
    # Phiên cũ lưu trước khi có "pages", "kind" vẫn đọc được (coi là phiên gợi ý 1 trang)
    time: float  # lúc tải trang gần nhất của phiên (đóng phiên sau SESSION_CLOSE_MINUTES phút)
    shown: list[int]  # các sự kiện đã cho xem, theo thứ tự card (nối tiếp qua các trang)
    pages: list[int]  # part của từng card trong "shown" (part đầu là 0)
    clicked: list[int]  # các sự kiện user đã bấm vào (được cộng phần điểm card bị lướt qua mất đi)
    kind: str  # FEED (mục "Gợi ý cho bạn") / RECOMMEND (mục gợi ý khác) / SEARCH (tìm kiếm)
    close_at: float  # phiên FEED: user đã mở phiên FEED mới -> đóng phiên này lúc close_at
    bonus: list[int]  # phiên SEARCH: các sự kiện đã được cộng điểm thưởng tìm kiếm


class UserScoreData(TypedDict):
    # Toàn bộ điểm của 1 user
    user_id: int
    # file lô cuối cùng đã tính (worker chạy lại file lô cũ thì bỏ qua, không cộng điểm 2 lần)
    last_batch_name: str
    scores: dict[str, ScoreItem]  # khóa là event_id dạng chuỗi
    sessions: dict[str, SessionData]  # khóa là session_id
