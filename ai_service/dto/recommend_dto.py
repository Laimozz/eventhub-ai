# DTO của API gợi ý, tìm kiếm, nhận log (routers/recommend_router.py).
# ...Input: dữ liệu API nhận vào. ...Response: dữ liệu API trả ra.

# thư viện: pydantic - khai báo lớp dữ liệu (BaseModel), tự kiểm tra kiểu khi tạo
from pydantic import BaseModel

# từ file: models/event_model.py - 1 sự kiện để hiển thị
from models.event_model import EventItem


class ViewLogInput(BaseModel):
    # 1 lần user xem trang chi tiết sự kiện (POST /log, frontend gửi khi user rời trang).
    # KHÔNG có user_id: user lấy từ JWT, nên không ai gửi log thay người khác được
    event_id: int  # sự kiện user vừa xem
    view_seconds: int = 0  # số giây user ở lại trang chi tiết
    session_id: str = ""  # mã phiên gợi ý nếu user bấm từ card gợi ý, còn lại để trống


class BackendLogInput(BaseModel):
    # 1 hành động đặt / mua vé (POST /internal/log, chỉ backend gửi, kèm X-Internal-Key)
    user_id: int  # backend lấy từ booking, không phải do người dùng gửi
    event_id: int
    action: str  # CHECKOUT (tạo booking PENDING) / BUY (booking chuyển sang PAID, gửi đúng 1 lần)
    session_id: str = ""


class LogResponse(BaseModel):
    status: str  # queued (đã vào hàng đợi) / ignored (khách chưa đăng nhập)


class QueueSizeResponse(BaseModel):
    size: int  # số log đang chờ trong RAM


class RecommendResponse(BaseModel):
    user_id: int
    session_id: str  # mã phiên gợi ý, frontend gửi lại khi user bấm vào card
    event_list: list[EventItem]


class FeedResponse(BaseModel):
    user_id: int
    session_id: str  # mã phiên, gửi lại khi bấm "Xem thêm" và khi user bấm vào card
    part: int  # part vừa trả (0 = lần hiện đầu tiên, mỗi lần bấm "Xem thêm" tăng 1)
    has_more: bool  # còn trang sau không
    event_list: list[EventItem]


class SearchResponse(BaseModel):
    query: str
    # mã phiên tìm kiếm (chỉ khi đã đăng nhập và có kết quả): gửi kèm log VIEW khi user bấm vào
    # kết quả, để sự kiện được cộng điểm thưởng tìm kiếm
    session_id: str = ""
    event_list: list[EventItem]


class VectorStatusResponse(BaseModel):
    vector_count: int  # số sự kiện đã có vector
    unread_change_count: int  # số sự kiện đang chờ tạo lại vector
