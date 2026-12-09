# Lớp thực thể của sự kiện (gợi ý, tìm kiếm).

# thư viện: pydantic - khai báo lớp dữ liệu (BaseModel), tự kiểm tra kiểu khi tạo
from pydantic import BaseModel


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


class FeedSession(BaseModel):
    # 1 phiên "Gợi ý cho bạn" giữ trong bộ nhớ tạm (feed_cache), xếp sẵn lúc mở phiên.
    # Bấm "Xem thêm" chỉ cắt tiếp 12 sự kiện trong event_list, không tính lại.
    user_id: int  # chủ phiên (người khác gửi session_id này thì không dùng được)
    time: float  # lần dùng gần nhất (giây), quá SESSION_CLOSE_MINUTES phút thì bị xóa
    event_list: list[EventItem]  # toàn bộ sự kiện gợi ý của phiên (tối đa 240), đã xếp
