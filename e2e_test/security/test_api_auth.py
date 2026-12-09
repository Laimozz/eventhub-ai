# Kiểm tra phân quyền các API gợi ý / nhận log: không ai gửi log thay người khác,
# không ai tự gửi "đã mua vé", không ai xem gợi ý cá nhân của người khác.
# Không cần DB thật cho phần log (chỉ bỏ log vào hàng đợi RAM).
# Phần /recommend có đọc sự kiện từ DB (chỉ đọc).
#
# Chạy (trong thư mục e2e_test/security): python test_api_auth.py

# thư viện chuẩn Python: os - đặt biến môi trường cho lần chạy test
import os

# thư viện chuẩn Python: sys - thêm đường dẫn import
import sys

TEST_FOLDER = os.path.dirname(os.path.abspath(__file__))
E2E_FOLDER = os.path.dirname(TEST_FOLDER)
sys.path.insert(0, E2E_FOLDER)
sys.path.insert(0, os.path.join(os.path.dirname(E2E_FOLDER), "ai_service"))

# từ file: e2e_test/jwt_test_helper.py - tạo khóa và JWT giả lập
from jwt_test_helper import make_test_secret, make_test_token

# Khóa và key riêng cho lần test này, phải đặt TRƯỚC khi import code của ai_service
TEST_SECRET = make_test_secret()
TEST_INTERNAL_KEY = "test-internal-key"
os.environ["JWT_SECRET"] = TEST_SECRET
os.environ["INTERNAL_API_KEY"] = TEST_INTERNAL_KEY
os.environ["EMBEDDING_ENABLED"] = "0"

# thư viện: fastapi - TestClient gọi API như frontend/backend thật mà không cần bật server
from fastapi.testclient import TestClient

# từ file: ai_service/main.py - app FastAPI
from main import app

# từ file: ai_service/workers/interaction_log_queue.py - hàng đợi RAM (để xem log nào đã được nhận)
from workers.interaction_log_queue import log_queue

client = TestClient(app)
USER_ID = 7
OTHER_USER_ID = 8


def bearer(token):
    # Header Authorization dạng "Bearer <token>"
    return {"Authorization": "Bearer " + token}


def take_all_queued_logs():
    # Lấy hết log đang nằm trong hàng đợi RAM (để xem server đã nhận log với user nào)
    log_list = []
    while log_queue.empty() == False:
        # hàm thư viện queue: lấy 1 phần tử, không chờ
        log_list.append(log_queue.get_nowait())
    return log_list


def main():
    good_token = make_test_token(TEST_SECRET, USER_ID)
    other_secret = make_test_secret()
    view_body = {"event_id": 12, "view_seconds": 30}

    # Mỗi phần tử: [tên trường hợp, mã HTTP nhận được, mã HTTP mong đợi]
    case_list = []

    def add_case(name, response, expected_status):
        case_list.append([name, response.status_code, expected_status])

    # --- Nhóm 1: POST /log (VIEW, frontend gửi kèm JWT) ---
    take_all_queued_logs()
    add_case("POST /log không có token", client.post("/log", json=view_body), 401)
    add_case(
        "POST /log token ký bằng khóa khác (giả mạo)",
        client.post("/log", json=view_body, headers=bearer(make_test_token(other_secret, USER_ID))),
        401,
    )
    add_case(
        "POST /log token đã hết hạn",
        client.post(
            "/log",
            json=view_body,
            headers=bearer(make_test_token(TEST_SECRET, USER_ID, seconds_left=-60)),
        ),
        401,
    )
    add_case(
        "POST /log dùng refresh token thay access token",
        client.post(
            "/log",
            json=view_body,
            headers=bearer(make_test_token(TEST_SECRET, USER_ID, token_type="refresh")),
        ),
        401,
    )
    add_case(
        "POST /log token của hệ thống khác (sai audience)",
        client.post(
            "/log",
            json=view_body,
            headers=bearer(make_test_token(TEST_SECRET, USER_ID, audience="other-app")),
        ),
        401,
    )
    add_case(
        "POST /log token chữ linh tinh",
        client.post("/log", json=view_body, headers=bearer("abc.def.ghi")),
        401,
    )
    add_case(
        "POST /log token hợp lệ (header)",
        client.post("/log", json=view_body, headers=bearer(good_token)),
        200,
    )
    add_case(
        "POST /log token hợp lệ (cookie access_token)",
        client.post("/log", json=view_body, cookies={"access_token": good_token}),
        200,
    )
    # Cố gửi log thay người khác (user_id trong body) và cố gửi BUY: server phải bỏ qua cả 2
    add_case(
        "POST /log body chứa user_id người khác + action BUY",
        client.post(
            "/log",
            json={"user_id": OTHER_USER_ID, "event_id": 12, "action": "BUY"},
            headers=bearer(good_token),
        ),
        200,
    )
    queued_list = take_all_queued_logs()

    # --- Nhóm 2: POST /internal/log (CHECKOUT / BUY, chỉ backend) ---
    buy_body = {"user_id": USER_ID, "event_id": 12, "action": "BUY"}
    add_case(
        "POST /internal/log BUY từ frontend (có JWT, không có key)",
        client.post("/internal/log", json=buy_body, headers=bearer(good_token)),
        401,
    )
    add_case(
        "POST /internal/log sai key",
        client.post("/internal/log", json=buy_body, headers={"X-Internal-Key": "sai"}),
        401,
    )
    add_case(
        "POST /internal/log backend gửi BUY",
        client.post("/internal/log", json=buy_body, headers={"X-Internal-Key": TEST_INTERNAL_KEY}),
        200,
    )
    add_case(
        "POST /internal/log backend gửi VIEW (không đúng kênh)",
        client.post(
            "/internal/log",
            json={"user_id": USER_ID, "event_id": 12, "action": "VIEW"},
            headers={"X-Internal-Key": TEST_INTERNAL_KEY},
        ),
        400,
    )
    backend_queued_list = take_all_queued_logs()

    # --- Nhóm 3: API gợi ý ---
    # Mục "Gợi ý cho bạn": khách xem được (ra sự kiện hot), có token thì cá nhân hóa
    add_case("GET /recommend/feed khách chưa đăng nhập", client.get("/recommend/feed"), 200)
    add_case(
        "GET /recommend/feed có token",
        client.get("/recommend/feed", headers=bearer(good_token)),
        200,
    )
    add_case(
        "GET /recommend/feed token sai -> coi là khách",
        client.get("/recommend/feed", headers=bearer("abc.def.ghi")),
        200,
    )
    add_case("GET /recommend/similar/12 khách", client.get("/recommend/similar/12"), 200)
    # 3 API gợi ý cũ đã gộp vào /recommend/feed, gọi lại phải không còn
    add_case(
        "GET /recommend/interest (API cũ đã gỡ)",
        client.get("/recommend/interest", headers=bearer(good_token)),
        404,
    )
    add_case("GET /recommend/hot (API cũ đã gỡ)", client.get("/recommend/hot"), 404)
    add_case("GET /search khách", client.get("/search", params={"q": "nhạc rock"}), 200)

    # --- Nhóm 4: API xem tình trạng hệ thống (chỉ backend) ---
    add_case("GET /queue-size không có key", client.get("/queue-size"), 401)
    add_case(
        "GET /queue-size có key",
        client.get("/queue-size", headers={"X-Internal-Key": TEST_INTERNAL_KEY}),
        200,
    )
    add_case("GET /vector-status không có key", client.get("/vector-status"), 401)

    # --- Nhóm 5: chatbot nhà tổ chức (JWT role ORGANIZER, hoặc backend gọi thay) ---
    organizer_token = make_test_token(TEST_SECRET, OTHER_USER_ID, role="ORGANIZER")
    add_case("GET /chat/conversations không có token", client.get("/chat/conversations"), 401)
    add_case(
        "GET /chat/conversations JWT CUSTOMER",
        client.get("/chat/conversations", headers=bearer(good_token)),
        403,
    )
    add_case(
        "GET /chat/conversations JWT ORGANIZER sai khóa",
        client.get(
            "/chat/conversations",
            headers=bearer(make_test_token(other_secret, OTHER_USER_ID, role="ORGANIZER")),
        ),
        401,
    )
    # Câu hỏi trống bị chặn ở router (400), tức là đã qua bước kiểm tra quyền, chưa cần DB
    add_case(
        "POST /chat JWT ORGANIZER (qua kiểm tra quyền)",
        client.post("/chat", json={"question": "  "}, headers=bearer(organizer_token)),
        400,
    )
    add_case(
        "POST /chat backend gọi thay (key + X-Organizer-Id)",
        client.post(
            "/chat",
            json={"question": "  "},
            headers={"X-Internal-Key": TEST_INTERNAL_KEY, "X-Organizer-Id": str(OTHER_USER_ID)},
        ),
        400,
    )
    take_all_queued_logs()

    # --- In kết quả ---
    pass_count = 0
    for case in case_list:
        mark = "LỖI    "
        if case[1] == case[2]:
            mark = "ĐÚNG   "
            pass_count = pass_count + 1
        print(mark + case[0].ljust(58) + " mong đợi " + str(case[2]) + " -> " + str(case[1]))

    # Log nhận được ở nhóm 1: phải đều là VIEW của đúng USER_ID (lấy từ token), không có BUY
    log_check_ok = len(queued_list) == 3
    for log_data in queued_list:
        if log_data["user_id"] != USER_ID or log_data["action"] != "VIEW":
            log_check_ok = False
    print()
    print("Log /log nhận được:", len(queued_list), "log")
    for log_data in queued_list:
        print("   user_id =", log_data["user_id"], "| action =", log_data["action"])
    print("-> đều là VIEW của user", USER_ID, "(lấy từ token):", log_check_ok)

    backend_check_ok = len(backend_queued_list) == 1 and backend_queued_list[0]["action"] == "BUY"
    print("Log /internal/log nhận được: chỉ 1 log BUY của backend:", backend_check_ok)

    total_count = len(case_list) + 2
    if log_check_ok == True:
        pass_count = pass_count + 1
    if backend_check_ok == True:
        pass_count = pass_count + 1
    print()
    print("KẾT QUẢ:", pass_count, "/", total_count, "trường hợp đúng")


if __name__ == "__main__":
    main()
