# Khuôn dữ liệu vào/ra của API gợi ý, tìm kiếm, nhận log (routers/recommend_router.py).

# thư viện: pydantic - khai báo khuôn dữ liệu (BaseModel), tự kiểm tra kiểu khi nhận/trả
from pydantic import BaseModel

# ====== DỮ LIỆU NHẬN VÀO ======


class LogInput(BaseModel):
    # 1 hành động của user với 1 sự kiện (POST /log)
    user_id: int  # phải là số, vì log được chia theo số dư của user_id
    event_id: int  # sự kiện user vừa tương tác
    action: str = "VIEW"  # VIEW (xem), CHECKOUT (bắt đầu đặt vé), BUY (mua thành công)
    view_seconds: int = 0  # chỉ dùng cho VIEW: số giây user ở lại trang chi tiết
    session_id: str = ""  # mã phiên gợi ý nếu user bấm từ card gợi ý, còn lại để trống


# ====== DỮ LIỆU TRẢ VỀ ======


class LogResponse(BaseModel):
    status: str  # queued (đã vào hàng đợi) / ignored (khách chưa đăng nhập)


class QueueSizeResponse(BaseModel):
    size: int  # số log đang chờ trong RAM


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

    # Mỗi API chỉ điền 1-2 trường điểm dưới đây, trường không dùng sẽ không xuất hiện
    interestScore: float | None = None  # /recommend/interest: điểm yêu thích
    relatedScore: float | None = None  # /recommend/related: độ liên quan
    hotScore: float | None = None  # /recommend/hot: vé bán / số ngày mở bán
    soldTicketCount: int | None = None  # /recommend/hot: số vé đã bán
    similarity: float | None = None  # /recommend/similar: độ giống (cosine)
    searchScore: float | None = None  # /search: điểm RRF
    vectorRank: int | None = None  # /search: hạng theo vector (0 = không có)
    keywordRank: int | None = None  # /search: hạng theo từ khóa (0 = không có)


class RecommendResponse(BaseModel):
    user_id: int
    session_id: str  # mã phiên gợi ý, frontend gửi lại khi user bấm vào card
    event_list: list[EventItem]


class SearchResponse(BaseModel):
    query: str
    event_list: list[EventItem]


class VectorStatusResponse(BaseModel):
    vector_count: int  # số sự kiện đã có vector
    unread_change_count: int  # số sự kiện đang chờ tạo lại vector
