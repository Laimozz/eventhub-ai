# Chấm tìm kiếm và gợi ý trên các sự kiện ĐANG MỞ, chạy đúng hàm của dịch vụ (search_events,
# find_similar_events) nên tính cả ngưỡng, lọc thành phố. Dùng kho vector đang có của dịch vụ (chỉ đọc).
# Chạy (PostgreSQL đang chạy, kho vector đã tạo xong): python evaluate_open_events.py
#   - Đúng (precision): trong các kết quả trả về, bao nhiêu % là đúng
#   - Đủ (recall): trong các sự kiện đúng, bao nhiêu % được trả về
#   - F1: trung bình điều hòa của 2 số trên
#   - Câu rác trả rỗng: câu không có sự kiện nào phù hợp thì phải không ra kết quả
import os
import sys
import time

TEST_FOLDER = os.path.dirname(os.path.abspath(__file__))
AI_SERVICE_FOLDER = os.path.join(os.path.dirname(os.path.dirname(TEST_FOLDER)), "ai_service")
sys.path.insert(0, AI_SERVICE_FOLDER)
# Kho vector của dịch vụ (phải đặt TRƯỚC khi import config)
os.environ["LOG_DATA_FOLDER"] = os.path.join(AI_SERVICE_FOLDER, "log_data")

from ai.event_vector_store import load_store
from ai.gemini_embedding import convert_query_to_vector
from services.recommendation_service import get_similar_events, search_events
from repositories.recommendation_event_repository import find_hot_events, get_not_ended_events_by_ids
from open_event_queries import TUNE_QUERY_LIST, CHECK_QUERY_LIST


def prepare_query(query_text):
    # Gói miễn phí giới hạn số lần gọi mỗi phút: hết lượt thì chờ rồi gọi lại
    while True:
        try:
            convert_query_to_vector(query_text)
            return
        except Exception as error:
            print("  chờ 30 giây:", str(error)[:60])
            time.sleep(30)


def evaluate(query_list, set_name):
    precision_list, recall_list, f1_list, first_right_list = [], [], [], []
    empty_count = 0
    no_match_count = 0
    for query_text, right_name_list in query_list:
        prepare_query(query_text)
        found_name_list = [item.name for item in search_events(0, query_text, 60).event_list]
        if len(right_name_list) == 0:
            no_match_count += 1
            if len(found_name_list) == 0:
                empty_count += 1
            else:
                print("  câu rác vẫn ra kết quả:", query_text, "->", found_name_list[:2])
            continue
        is_right_list = [
            any(name.startswith(right_name) for right_name in right_name_list)
            for name in found_name_list
        ]
        right_count = sum(is_right_list)
        precision = right_count / len(found_name_list) if found_name_list else 0
        recall = right_count / len(right_name_list)
        precision_list.append(precision)
        recall_list.append(recall)
        f1_list.append(2 * precision * recall / (precision + recall) if right_count else 0)
        first_right_list.append(1 if is_right_list[:1] == [True] else 0)
        if f1_list[-1] < 0.6:
            print("  yếu:", query_text, "->", [name[:30] for name in found_name_list[:5]])
    count = len(precision_list)
    print(
        f"{set_name}: kết quả đầu đúng {sum(first_right_list)}/{count}, "
        f"đúng {sum(precision_list) / count:.3f}, đủ {sum(recall_list) / count:.3f}, "
        f"F1 {sum(f1_list) / count:.3f}, câu rác trả rỗng {empty_count}/{no_match_count}"
    )


def evaluate_similar():
    # 5 sự kiện trong mục "Có thể bạn cũng thích" có bao nhiêu % cùng thể loại
    event_list = get_not_ended_events_by_ids(list(find_hot_events([], 1.0, 500)))
    precision_list = []
    empty_count = 0
    for event_item in event_list:
        similar_list = get_similar_events(0, event_item.id, 5).event_list
        if len(similar_list) == 0:
            empty_count += 1
            continue
        same_count = sum(item.categoryName == event_item.categoryName for item in similar_list)
        precision_list.append(same_count / len(similar_list))
    print(
        f"Giống nhau ({len(event_list)} sự kiện đang mở): cùng thể loại "
        f"{sum(precision_list) / len(precision_list):.3f}, không có gợi ý nào: {empty_count}"
    )


if __name__ == "__main__":
    if load_store() is False:
        sys.exit("Kho vector chưa tạo xong, hãy chạy AI service trước")
    evaluate(TUNE_QUERY_LIST, "TUNE (dùng để chọn ngưỡng)")
    evaluate(CHECK_QUERY_LIST, "CHECK (chỉ để kiểm tra)")
    evaluate_similar()
