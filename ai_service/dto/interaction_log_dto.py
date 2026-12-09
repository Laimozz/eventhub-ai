# DTO log hành vi user: dữ liệu đi từ API sang worker (qua hàng đợi RAM và file .batch).
# Luồng đi của 1 log:
#
#   routers/recommendation_router.py, services/recommendation_service.py  tạo log (ActionLog, ShowLog)
#     -> workers/interaction_log_queue.py     gom thành lô, ghi file .batch (mỗi dòng 1 log dạng JSON)
#     -> workers/interaction_score_worker.py        đọc file lô
#     -> services/interaction_score_service.py tính điểm yêu thích từ log
#
# Dùng TypedDict (không dùng class Pydantic như schema của API):
#   - Dữ liệu đã được kiểm tra ở cửa vào API
#     (ViewLogInput, BackendLogInput cùng thư mục dto/),
#     ở đây chỉ cần khai báo rõ log có những trường nào, không cần kiểm tra lại.
#   - TypedDict vẫn là dict, ghi ra JSON và đọc lại được ngay, không phải đổi qua lại.
#   - Gần như không tốn thời gian: đo trên máy 8 nhân, tạo 1 log bằng TypedDict mất 0,8 micro giây,
#     bằng class Pydantic mất 4,0 micro giây (POST /log nhận tới 1500 log mỗi giây).

# thư viện chuẩn Python: typing - TypedDict khai báo dict có những trường nào, kiểu gì
from typing import TypedDict


class ActionLog(TypedDict):
    # 1 hành động của user với 1 sự kiện
    user_id: int
    action: str  # VIEW (xem trang chi tiết) / CHECKOUT (bắt đầu đặt vé) / BUY (mua thành công)
    event_id: int
    view_seconds: int  # chỉ dùng cho VIEW: số giây user ở lại trang chi tiết, còn lại là 0
    session_id: str  # mã phiên gợi ý nếu user bấm từ card gợi ý, còn lại để trống
    time: float  # lúc server nhận log (số giây tính từ 1970, lấy bằng time.time())


class ShowLog(TypedDict, total=False):
    # API gợi ý / tìm kiếm vừa cho user xem 1 trang sự kiện (mở "phiên", hoặc thêm trang vào phiên).
    # Sau SESSION_CLOSE_MINUTES phút, phiên gợi ý có card được bấm thì card bị lướt qua bị trừ điểm.
    # Log cũ không có "kind", "page": coi là phiên gợi ý, trang 0
    user_id: int
    action: str  # luôn là "SHOW"
    session_id: str  # mã phiên, trả cho frontend để gửi kèm khi user bấm vào card
    shown_event_ids: list[int]  # các sự kiện đã cho xem, theo đúng thứ tự card trên màn hình
    page: int  # part thứ mấy của phiên (0 = lần hiện đầu, bấm "Xem thêm" thì tăng 1)
    kind: str  # FEED (mục "Gợi ý cho bạn") / RECOMMEND (mục gợi ý khác) / SEARCH (tìm kiếm)
    time: float
