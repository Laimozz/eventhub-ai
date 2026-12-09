# Khuôn dữ liệu vào/ra của API gợi ý, tìm kiếm, nhận log (routers/recommend_router.py).

# thư viện: pydantic - khai báo khuôn dữ liệu (BaseModel), tự kiểm tra kiểu khi nhận/trả
from pydantic import BaseModel

# ====== DỮ LIỆU NHẬN VÀO ======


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


# ====== DỮ LIỆU TRẢ VỀ ======


class LogResponse(BaseModel):
    status: str  # queued (đã vào hàng đợi) / ignored (khách chưa đăng nhập)


class QueueSizeResponse(BaseModel):
    size: int  # số log đang chờ trong RAM


class EventMatch(BaseModel):
    # 1 sự kiện ứng viên kèm điểm, trước khi lấy thông tin hiển thị (EventItem) từ DB.
    # Kho vector và câu SQL sự kiện hot trả về danh sách EventMatch, xếp điểm cao trước.
    event_id: int
    score: float | None = None  # độ giống cosine (search / similar), điểm hot, điểm yêu thích
    source: str = ""  # search / similar / hot / upcoming / favorite


class EventItem(BaseModel):
    # 1 sự kiện để hiển thị trên card gợi ý / kết quả tìm kiếm.
    # Tên trường viết kiểu camelCase cho giống backend và frontend.
    id: int
    name: str
    description: str | None = None
    thumbnailImageUrl: str | None = None
    bannerImageUrl: str | None = None
    startTime: str  # dạng 2026-12-01T19:30:00 (giờ UTC)
    endTime: str
    city: str | None = None
    address: str | None = None
    categoryName: str | None = None
    startingPrice: float  # giá vé rẻ nhất
    status: str | None = None  # trạng thái sự kiện: APPROVED / ONGOING
    salesStatus: str | None = None  # ON_SALE / SOLD_OUT / NOT_ON_SALE / SALES_ENDED / UNAVAILABLE

    # Mỗi API chỉ điền 1-2 trường điểm dưới đây, trường không dùng sẽ không xuất hiện
    feedSource: str | None = None  # /recommend/feed: favorite / similar / hot / upcoming
    # Điểm theo nguồn của card trong mục "Gợi ý cho bạn" (feedSource)
    interestScore: float | None = None  # favorite: điểm yêu thích
    relatedScore: float | None = None  # similar: độ giống các sự kiện gốc
    hotScore: float | None = None  # hot: vé bán / số ngày mở bán
    similarity: float | None = None  # /recommend/similar: độ giống (cosine)
    searchScore: float | None = None  # /search: độ giống (cosine) với câu tìm kiếm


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


class FeedSession(BaseModel):
    # 1 phiên "Gợi ý cho bạn" giữ trong bộ nhớ tạm (feed_cache), xếp sẵn lúc mở phiên.
    # Bấm "Xem thêm" chỉ cắt tiếp 12 sự kiện trong event_list, không tính lại.
    user_id: int  # chủ phiên (người khác gửi session_id này thì không dùng được)
    time: float  # lần dùng gần nhất (giây), quá SESSION_CLOSE_MINUTES phút thì bị xóa
    event_list: list[EventItem]  # toàn bộ sự kiện gợi ý của phiên (tối đa 240), đã xếp


class SearchResponse(BaseModel):
    query: str
    # mã phiên tìm kiếm (chỉ khi đã đăng nhập và có kết quả): gửi kèm log VIEW khi user bấm vào
    # kết quả, để sự kiện được cộng điểm thưởng tìm kiếm
    session_id: str = ""
    event_list: list[EventItem]


class VectorStatusResponse(BaseModel):
    vector_count: int  # số sự kiện đã có vector
    unread_change_count: int  # số sự kiện đang chờ tạo lại vector
