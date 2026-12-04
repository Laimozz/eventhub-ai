# Tạo JWT giả lập cho test, đúng định dạng backend Spring cấp (JwtService.createAccessToken):
# subject = user_id, issuer "eventhub", audience "eventhub-api", token_type "access", sid, role.
# Chỉ dùng trong test, với khóa bí mật sinh ngẫu nhiên lúc chạy (không dùng khóa thật).

# thư viện chuẩn Python: base64 - mã hóa khóa bí mật thành chuỗi Base64
# (giống JWT_SECRET của backend)
import base64

# thư viện chuẩn Python: secrets - sinh khóa bí mật ngẫu nhiên an toàn
import secrets

# thư viện chuẩn Python: time - thời gian tạo và hết hạn của token
import time

# thư viện: PyJWT - ký JWT bằng HS256
import jwt

TEST_ACCESS_TOKEN_SECONDS = 15 * 60  # giống JWT_ACCESS_TOKEN_TTL mặc định của backend (15 phút)


def make_test_secret():
    # Khóa bí mật ngẫu nhiên 32 byte, trả về dạng Base64 (đặt vào biến môi trường JWT_SECRET)
    # hàm thư viện secrets: sinh byte ngẫu nhiên
    key_bytes = secrets.token_bytes(32)
    # hàm thư viện base64: byte -> chuỗi Base64
    return base64.b64encode(key_bytes).decode("ascii")


def make_test_token(
    secret_base64,
    user_id,
    role="CUSTOMER",
    seconds_left=TEST_ACCESS_TOKEN_SECONDS,
    token_type="access",
    audience="eventhub-api",
):
    # Tạo 1 access token cho user_id. Các tham số còn lại để test token sai
    # (hết hạn: seconds_left âm, sai loại: token_type khác, sai audience...)
    now = int(time.time())
    claims = {
        "iss": "eventhub",
        "aud": [audience],
        "sub": str(user_id),
        "jti": secrets.token_hex(8),
        "iat": now,
        "exp": now + seconds_left,
        "token_type": token_type,
        "sid": "1",
        "role": role,
    }
    # hàm thư viện base64: chuỗi Base64 -> byte khóa
    key_bytes = base64.b64decode(secret_base64)
    # hàm thư viện PyJWT: ký token bằng HS256
    return jwt.encode(claims, key_bytes, algorithm="HS256")
