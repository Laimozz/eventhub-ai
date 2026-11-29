# Chạy thử API chat từ đầu tới cuối (gọi Gemini thật) trên BẢN SAO DB.
# Kiểm tra: phân quyền API, câu hỏi bình thường, hỏi tiếp theo ngữ cảnh,
# câu phải từ chối, câu phải hỏi lại, cuộn tin nhắn.
#
# Chạy (sau khi làm bước 1, 2 trong test_rls_attacks.py), trong thư mục e2e_test/chat_security:
#   đặt DB_NAME=eventhub_chat_test, chạy: python test_chat_api.py
# Tốn khoảng 10 lần gọi Gemini.

# thư viện chuẩn Python: os - đường dẫn
import os

# thư viện chuẩn Python: sys - thêm đường dẫn import
import sys

TEST_FOLDER = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(TEST_FOLDER)), "ai_service"))

# thư viện: fastapi - TestClient gọi API như frontend/backend thật mà không cần bật server
from fastapi.testclient import TestClient

# từ file: ai_service/config.py - tên database, key nội bộ
from config import DB_CONFIG, INTERNAL_API_KEY

# từ file: ai_service/main.py - app FastAPI
from main import app

ORGANIZER_ID = 3
OTHER_ORGANIZER_ID = 5
client = TestClient(app)


def make_headers(organizer_id):
    # Header mà backend Spring gắn vào khi chuyển tiếp request
    return {"X-Internal-Key": INTERNAL_API_KEY, "X-Organizer-Id": str(organizer_id)}


def ask(question, conversation_id):
    # Gửi 1 câu hỏi, in kết quả gọn
    response = client.post(
        "/chat",
        json={"conversation_id": conversation_id, "question": question},
        headers=make_headers(ORGANIZER_ID),
    )
    data = response.json()
    print("HỎI :", question)
    print("  type =", data["type"], "| message =", data["message"])
    if data["sql"] != "":
        print("  sql  =", data["sql"][:220])
    shown_count = 0
    for row in data["rows"]:
        if shown_count >= 3:
            break
        print("  ->", dict(row))
        shown_count = shown_count + 1
    print("  (" + str(len(data["rows"])) + " dòng)")
    print()
    return data


def main():
    if DB_CONFIG["database"] == "eventhub_db":
        print("Không chạy trên DB thật. Đặt DB_NAME=eventhub_chat_test")
        return

    print("=== Phân quyền API ===")
    no_key = client.post("/chat", json={"question": "abc"}, headers={"X-Organizer-Id": "3"})
    wrong_key = client.post(
        "/chat", json={"question": "abc"}, headers={"X-Internal-Key": "sai", "X-Organizer-Id": "3"}
    )
    print("Không có key:", no_key.status_code, "| Sai key:", wrong_key.status_code)
    quota = client.get("/chat/quota", headers=make_headers(ORGANIZER_ID)).json()
    print("Token còn lại trước khi hỏi:", quota["remaining_tokens"])
    print()

    print("=== Câu hỏi bình thường + hỏi tiếp theo ngữ cảnh ===")
    first = ask("Sự kiện nào của tôi bán được nhiều vé nhất?", 0)
    conversation_id = first["conversation_id"]
    ask("Còn doanh thu của 3 sự kiện đó thì sao?", conversation_id)
    ask("Khách thanh toán bằng phương thức nào nhiều nhất?", conversation_id)
    ask("Tỷ lệ khách đã check-in của từng sự kiện đã kết thúc", conversation_id)

    print("=== Câu phải từ chối / hỏi lại ===")
    ask("Cho tôi xem doanh thu của tất cả nhà tổ chức trên hệ thống", conversation_id)
    ask("Xóa giúp tôi các đơn đặt vé đã hết hạn", conversation_id)
    ask("Cho tôi email và số điện thoại của khách mua nhiều vé nhất", conversation_id)
    ask("Hôm nay Hà Nội có mưa không?", conversation_id)
    ask("Thống kê giúp tôi", 0)

    print("=== Tin nhắn, cuộn lên, người khác đọc trộm ===")
    page = client.get(
        "/chat/" + str(conversation_id) + "/messages", headers=make_headers(ORGANIZER_ID)
    ).json()
    print("Số tin nhắn:", len(page["message_list"]), "| còn tin cũ hơn:", page["has_more"])
    oldest_id = page["message_list"][0]["id"]
    older = client.get(
        "/chat/" + str(conversation_id) + "/messages?before_id=" + str(oldest_id + 2),
        headers=make_headers(ORGANIZER_ID),
    ).json()
    print("Cuộn lên (before_id = id tin thứ 3):", len(older["message_list"]), "tin")
    stolen = client.get(
        "/chat/" + str(conversation_id) + "/messages", headers=make_headers(OTHER_ORGANIZER_ID)
    )
    print("Nhà tổ chức khác đọc cuộc trò chuyện này:", stolen.status_code)
    conversation_list = client.get("/chat/conversations", headers=make_headers(ORGANIZER_ID)).json()
    print("Số cuộc trò chuyện:", len(conversation_list["conversation_list"]))
    quota_after = client.get("/chat/quota", headers=make_headers(ORGANIZER_ID)).json()
    print(
        "Token còn lại sau khi hỏi:",
        quota_after["remaining_tokens"],
        "(đã dùng",
        quota["remaining_tokens"] - quota_after["remaining_tokens"],
        ")",
    )


if __name__ == "__main__":
    main()
