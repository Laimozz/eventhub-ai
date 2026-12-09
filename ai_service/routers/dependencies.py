# Các hàm kiểm tra quyền, gắn vào API bằng Depends (FastAPI chạy hàm này TRƯỚC khi chạy API).
# Mọi kiểm tra quyền của dự án nằm ở 1 chỗ này:
#   get_current_user     : user đã đăng nhập (JWT hợp lệ), trả về user_id. Không có thì 401
#   get_optional_user    : khách hoặc user. Có JWT hợp lệ thì trả user_id, không có thì 0
#   check_internal_key   : chỉ backend Spring được gọi (header X-Internal-Key). Sai thì 401
#   get_current_organizer: nhà tổ chức. Cách 1: frontend gọi thẳng, JWT có role ORGANIZER.
#                          Cách 2: backend gọi thay (X-Internal-Key + X-Organizer-Id)
#
# Các hàm viết bằng async def vì chỉ tính toán trên RAM (không gọi DB, không đọc file):
# chạy thẳng trên vòng lặp chính của server, không phải chuyển sang thread pool,
# nên POST /log vẫn nhận được rất nhiều log mỗi giây.

# thư viện chuẩn Python: base64 - giải mã khóa bí mật JWT_SECRET (backend lưu dạng Base64)
import base64

# thư viện chuẩn Python: functools - lru_cache nhớ kết quả kiểm tra của các token gặp gần đây
import functools

# thư viện chuẩn Python: time - so thời gian hiện tại với hạn dùng của token
import time

# thư viện: PyJWT - kiểm tra chữ ký và hạn dùng của JWT
import jwt

# thư viện: fastapi - đọc header (Header), báo lỗi HTTP (HTTPException),
# Request: request gốc (đọc cookie và header trực tiếp)
from fastapi import Header, HTTPException, Request

# từ file: config.py - khóa bí mật JWT, key nội bộ
from config import JWT_SECRET, INTERNAL_API_KEY

# ====== Hằng số chỉ dùng trong file này ======
JWT_ISSUER = "eventhub"  # giống ISSUER trong JwtService.java
JWT_AUDIENCE = "eventhub-api"  # giống AUDIENCE trong JwtService.java
# Backend đặt access token trong cookie httpOnly tên này (AuthCookies.java, path "/api").
# Trình duyệt chỉ gửi cookie khi gọi đường dẫn bắt đầu bằng /api,
# nên frontend phải proxy AI service vào /api/ai-service/... (xem README)
ACCESS_TOKEN_COOKIE_NAME = "access_token"
# Nhớ kết quả kiểm tra của bấy nhiêu token gần nhất (mỗi token chỉ tính chữ ký 1 lần)
JWT_CACHE_SIZE = 10000

# Khóa bí mật dạng byte (giải mã 1 lần lúc khởi động). Chưa đặt JWT_SECRET thì mọi JWT bị từ chối
jwt_key = b""
if JWT_SECRET != "":
    # hàm thư viện base64: chuỗi Base64 -> byte (giống Base64.getDecoder() trong JwtService.java)
    jwt_key = base64.b64decode(JWT_SECRET)


def read_token(request):
    # Lấy access token: ưu tiên cookie (trình duyệt tự gửi),
    # không có thì lấy header "Authorization: Bearer <token>" (test, công cụ gọi API).
    # Đọc thẳng từ request thay vì khai báo Cookie(...) và Header(...) làm tham số:
    # đo trên máy 8 nhân, cách khai báo tham số tốn thêm khoảng 55 micro giây mỗi request,
    # đủ làm POST /log quá tải ở 1500 log/giây
    cookie_token = request.cookies.get(ACCESS_TOKEN_COOKIE_NAME)
    if cookie_token is not None:
        if cookie_token != "":
            return cookie_token
    authorization = request.headers.get("authorization")
    if authorization is not None:
        if authorization.startswith("Bearer "):
            return authorization[len("Bearer ") :]
    return ""


@functools.lru_cache(maxsize=JWT_CACHE_SIZE)
def verify_token(token):
    # Kiểm tra JWT giống JwtService.verify của backend.
    # Trả về (user_id, hạn dùng tính bằng giây, role), token sai thì trả về (0, 0, "").
    #
    # Tính chữ ký HS256 tốn CPU, mà cùng 1 user gửi rất nhiều log với CÙNG 1 token,
    # nên nhớ kết quả theo token (lru_cache, tối đa JWT_CACHE_SIZE token gần nhất):
    # mỗi token chỉ tính chữ ký 1 lần, các lần sau chỉ tra bảng nhớ.
    # Đo trên máy 8 nhân: không nhớ thì ở 1500 log/giây chỉ trả lời được 50% request.
    # Hạn dùng vẫn được kiểm tra lại mỗi lần ở get_user_id_from_token.
    try:
        # hàm thư viện PyJWT: kiểm tra chữ ký HS256, hạn dùng (exp), issuer, audience
        claims = jwt.decode(
            token,
            jwt_key,
            algorithms=["HS256"],
            issuer=JWT_ISSUER,
            audience=JWT_AUDIENCE,
            options={"require": ["exp", "iat", "sub", "iss", "aud"]},
        )
    except jwt.InvalidTokenError:
        return (0, 0, "")

    # Chỉ nhận access token (giống backend), id user phải là số dương
    if claims.get("token_type") != "access":
        return (0, 0, "")
    subject = str(claims["sub"])
    if subject.isdigit() == False:
        return (0, 0, "")
    # role: CUSTOMER / ORGANIZER / STAFF / ADMIN (JwtService.createAccessToken ghi vào claim "role")
    return (int(subject), claims["exp"], str(claims.get("role", "")))


def get_user_from_token(token):
    # Trả về (user_id, role) của token, token sai hoặc đã hết hạn thì trả về (0, "").
    # Chỉ kiểm tra chữ ký và hạn dùng, KHÔNG tra phiên đăng nhập trong DB (để nhanh):
    # người vừa đăng xuất vẫn dùng được tới khi token hết hạn
    # (JWT_ACCESS_TOKEN_TTL của backend, mặc định 15 phút)
    if token == "" or jwt_key == b"":
        return (0, "")
    result = verify_token(token)
    user_id = result[0]
    expire_time = result[1]
    # Token đã nhớ từ trước vẫn phải còn hạn tại thời điểm này
    # hàm thư viện time: thời gian hiện tại (giây)
    if user_id <= 0 or time.time() >= expire_time:
        return (0, "")
    return (user_id, result[2])


def get_user_id_from_token(token):
    # Trả về user_id của token, token sai hoặc đã hết hạn thì trả về 0
    return get_user_from_token(token)[0]


async def get_current_user(request: Request):
    # Bắt buộc đăng nhập. Trả về user_id lấy từ JWT (không bao giờ lấy từ body hay URL)
    user_id = get_user_id_from_token(read_token(request))
    if user_id <= 0:
        raise HTTPException(status_code=401, detail="Chưa đăng nhập hoặc phiên đã hết hạn")
    return user_id


async def get_current_user_and_role(request: Request):
    # Bắt buộc đăng nhập. Trả về (user_id, role) lấy từ JWT
    user_id, role = get_user_from_token(read_token(request))
    if user_id <= 0:
        raise HTTPException(status_code=401, detail="Chưa đăng nhập hoặc phiên đã hết hạn")
    return (user_id, role)


async def get_optional_user(request: Request):
    # Không bắt buộc đăng nhập (khách cũng dùng được).
    # Có JWT hợp lệ thì trả user_id, không có hoặc sai thì coi là khách (0)
    return get_user_id_from_token(read_token(request))


async def check_internal_key(x_internal_key: str = Header("")):
    # Chỉ backend Spring (biết INTERNAL_API_KEY) mới gọi được
    if INTERNAL_API_KEY == "" or x_internal_key != INTERNAL_API_KEY:
        raise HTTPException(status_code=401, detail="Không có quyền gọi API này")
    return True


async def get_current_organizer(
    request: Request, x_internal_key: str = Header(""), x_organizer_id: int = Header(0)
):
    # Trả về id nhà tổ chức, theo 1 trong 2 cách:
    #   Cách 1 (frontend gọi thẳng qua proxy /api/ai-service): JWT hợp lệ và role = ORGANIZER.
    #          id nhà tổ chức lấy từ JWT, không lấy từ body hay header của người dùng
    #   Cách 2 (backend gọi thay): X-Internal-Key đúng + X-Organizer-Id
    #          (backend đã tự kiểm tra JWT, phiên đăng nhập và role ORGANIZER)
    user_id, role = get_user_from_token(read_token(request))
    if user_id > 0:
        if role != "ORGANIZER":
            raise HTTPException(status_code=403, detail="Chỉ nhà tổ chức mới dùng được chatbot này")
        return user_id

    await check_internal_key(x_internal_key)
    if x_organizer_id <= 0:
        raise HTTPException(status_code=401, detail="Không có quyền gọi API này")
    return x_organizer_id
