# Kiểm tra gợi ý "liên quan" với người dùng giả lập, chạy đúng luồng thật của dự án:
#   log hành vi (VIEW / CHECKOUT / BUY) -> công thức điểm yêu thích -> chọn sự kiện gốc -> embedding -> gợi ý liên quan
# Với mỗi người dùng, đếm trong 6 gợi ý có bao nhiêu sự kiện đúng chủ đề người đó quan tâm.
#
# Chạy (PostgreSQL phải đang chạy, trong thư mục e2e_test/embedding_models):
#   python test_related_personas.py
#   (muốn so model khác: đặt biến môi trường RELATED_MODEL_NAME trước khi chạy)
#
# Lưu ý: chỉ ĐỌC sự kiện trong DB. Điểm và vector của bài test ghi vào thư mục run_data riêng, không đụng log_data thật.

# thư viện chuẩn Python: os - đường dẫn, biến môi trường
import os
# thư viện chuẩn Python: sys - thêm đường dẫn import
import sys
# thư viện chuẩn Python: shutil - xóa thư mục dữ liệu của lần chạy trước
import shutil
# thư viện chuẩn Python: time - lấy thời gian hiện tại
import time

TEST_FOLDER = os.path.dirname(os.path.abspath(__file__))
PROJECT_FOLDER = os.path.dirname(os.path.dirname(TEST_FOLDER))
RUN_DATA_FOLDER = os.path.join(TEST_FOLDER, "run_data")

# Phải đặt thư mục dữ liệu riêng TRƯỚC khi import code của ai_service (config.py đọc biến này lúc import)
if os.path.exists(RUN_DATA_FOLDER):
    # hàm thư viện shutil: xóa dữ liệu của lần chạy trước
    shutil.rmtree(RUN_DATA_FOLDER)
os.environ["LOG_DATA_FOLDER"] = RUN_DATA_FOLDER
sys.path.insert(0, os.path.join(PROJECT_FOLDER, "ai_service"))

# từ file: ai_service/config.py - tạo thư mục dữ liệu, tên 2 model
from config import make_folders, SEARCH_MODEL_NAME, RELATED_MODEL_NAME
# từ file: ai_service/db.py - lấy nội dung tất cả sự kiện (chỉ đọc)
from db import get_event_texts
# từ file: ai_service/embedding.py - mã hóa chữ bằng 1 model, ghép thông tin sự kiện thành chữ
from embedding import encode_texts, make_event_text
# từ file: ai_service/vector_store.py - đưa vector vào kho trên RAM
from vector_store import upsert_vectors
# từ file: ai_service/score.py - áp dụng log vào điểm, xóa điểm quá nhỏ, ghi file điểm
from score import update_user_with_logs, remove_small_scores, write_user_file
# từ file: ai_service/recommend.py - gợi ý liên quan
from recommend import get_related_events
# từ file: ai_service/db.py - đọc thể loại và trạng thái của sự kiện
from db import run_query, NOW_UTC

TOP_K = 6
NOW_TIME = time.time()


def view(event_id, view_seconds, seconds_ago):
    # Tạo 1 log xem sự kiện (seconds_ago giây trước)
    return {"action": "VIEW", "event_id": event_id, "view_seconds": view_seconds, "session_id": "", "time": NOW_TIME - seconds_ago}


def action(action_name, event_id, seconds_ago):
    # Tạo 1 log đặt vé (CHECKOUT) hoặc mua vé (BUY)
    return {"action": action_name, "event_id": event_id, "view_seconds": 0, "session_id": "", "time": NOW_TIME - seconds_ago}


# Mỗi người dùng: tên, danh sách log hành vi, chủ đề (thể loại) được coi là "đúng" khi chấm
PERSONA_LIST = [
    ["Fan EDM (xem 2 sự kiện EDM)", [view(12, 120, 3600), view(32, 60, 1800)], ["Âm nhạc"]],
    ["Dân chạy bộ (mua vé marathon, xem thêm 1 giải)",
     [view(15, 90, 7200), action("CHECKOUT", 15, 7000), action("BUY", 15, 6900), view(3, 40, 600)], ["Thể thao"]],
    ["Dân công nghệ AI (xem 2 hội thảo AI, đặt vé Cloud)",
     [view(17, 100, 5000), view(42, 80, 4000), view(19, 60, 3000), action("CHECKOUT", 19, 2900)], ["Công nghệ & Hội thảo"]],
    ["Tín đồ ẩm thực (xem lễ hội ẩm thực, cà phê)", [view(22, 120, 3000), view(51, 90, 2000)], ["Ẩm thực & Lễ hội văn hóa"]],
    ["Yêu nghệ thuật (mua vé triển lãm tranh)", [view(20, 60, 9000), action("BUY", 20, 8800)], ["Nghệ thuật & Triển lãm"]],
    ["Thích nhạc nhẹ (xem acoustic Đà Lạt, Vũ.)", [view(31, 120, 4000), view(11, 100, 3000)], ["Âm nhạc"]],
    ["Khởi nghiệp (xem ngày hội gọi vốn)", [view(24, 120, 2000)], ["Kinh doanh & Khởi nghiệp"]],
]


def get_event_info():
    # Lấy tên, thể loại, còn mở bán hay không của mọi sự kiện (thể loại chỉ dùng để CHẤM, không dùng để gợi ý)
    sql = ("SELECT e.id, e.name, c.name AS category_name, "
           "(e.status IN ('APPROVED', 'ONGOING') AND e.end_time > " + NOW_UTC + ") AS is_open "
           "FROM events e JOIN categories c ON c.id = e.categories_id")
    info_by_id = {}
    for row in run_query(sql, {}):
        info_by_id[row["id"]] = row
    return info_by_id


def count_best_possible(info_by_id, good_category_list, log_list):
    # Số sự kiện đúng chủ đề còn mở bán mà hàm có thể gợi ý (trừ các sự kiện user đã tương tác), tối đa TOP_K
    touched_id_list = []
    for log_data in log_list:
        touched_id_list.append(log_data["event_id"])

    count = 0
    for event_id in info_by_id:
        info = info_by_id[event_id]
        if info["is_open"] == True and info["category_name"] in good_category_list and event_id not in touched_id_list:
            count = count + 1
    if count > TOP_K:
        return TOP_K
    return count


def build_vectors():
    # Mã hóa tất cả sự kiện bằng 2 model, đưa vào kho vector trên RAM.
    # Không dùng event_vector_sync vì nó đánh dấu PROCESSED trong event_ai_sync_logs của DB thật
    event_row_list = get_event_texts(None)
    text_list = []
    id_list = []
    for event_row in event_row_list:
        text_list.append(make_event_text(event_row))
        id_list.append(event_row["id"])
    upsert_vectors(id_list, encode_texts(SEARCH_MODEL_NAME, text_list), encode_texts(RELATED_MODEL_NAME, text_list))


def main():
    make_folders()
    print("Model gợi ý liên quan:", RELATED_MODEL_NAME)
    build_vectors()
    info_by_id = get_event_info()

    total_hit = 0
    total_best = 0
    user_id = 900
    for persona in PERSONA_LIST:
        persona_name = persona[0]
        log_list = persona[1]
        good_category_list = persona[2]
        user_id = user_id + 1

        # --- Bước 1: chạy đúng công thức điểm yêu thích, ghi file điểm của user giả ---
        for log_data in log_list:
            log_data["user_id"] = user_id
        user_data = {"user_id": user_id, "last_batch_name": "", "scores": {}, "sessions": {}}
        update_user_with_logs(user_data, log_list)
        remove_small_scores(user_data, NOW_TIME)
        write_user_file(user_data)

        # --- Bước 2: gọi đúng hàm gợi ý liên quan của API, chấm theo chủ đề ---
        related_list = get_related_events(user_id, TOP_K, NOW_TIME)
        hit = 0
        print()
        print("=== " + persona_name)
        for event_data in related_list:
            category_name = info_by_id[event_data["id"]]["category_name"]
            mark = "  "
            if category_name in good_category_list:
                hit = hit + 1
                mark = "OK"
            print("  " + mark + " " + str(event_data["id"]).rjust(3) + "  " + str(event_data["relatedScore"]).ljust(7)
                  + " [" + category_name + "] " + event_data["name"][:50])

        best = count_best_possible(info_by_id, good_category_list, log_list)
        print("  -> đúng chủ đề: " + str(hit) + "/" + str(TOP_K) + " (tối đa làm được: " + str(best) + ")")
        total_hit = total_hit + hit
        total_best = total_best + best

    print()
    print("TỔNG: " + str(total_hit) + " gợi ý đúng chủ đề / tối đa làm được " + str(total_best)
          + " (" + str(round(total_hit * 100 / total_best, 1)) + "%)")


if __name__ == "__main__":
    main()
