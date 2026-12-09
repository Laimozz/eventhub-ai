# Đánh giá chất lượng tìm kiếm và gợi ý "liên quan" bằng số liệu (vector Gemini).
# Chạy (PostgreSQL phải đang chạy, có GEMINI_API_KEY, trong thư mục e2e_test/embedding_models):
#   python evaluate_search.py
#
# Tìm kiếm: xếp hạng bằng vector Gemini trên bộ câu hỏi search_queries.json
#   - Recall@5 : trong các sự kiện đúng, bao nhiêu % nằm trong 5 kết quả đầu
#   - MRR@10   : 1 / thứ hạng của sự kiện đúng đầu tiên (trong 10 kết quả đầu), càng gần 1 càng tốt
#   - nDCG@10  : chấm điểm cả danh sách 10 kết quả, sự kiện đúng càng đứng trên càng được nhiều điểm
# Gợi ý "liên quan": với mỗi sự kiện, xem 5 sự kiện giống nhất theo vector có cùng thể loại không
# (Precision@5). Thể loại KHÔNG được dùng để gợi ý, chỉ dùng làm "đáp án" để chấm.

# thư viện chuẩn Python: sys, os, json, math, time
import sys
import os
import json
import math
import time

EVALUATION_FOLDER = os.path.dirname(os.path.abspath(__file__))
# Thư mục này nằm ở e2e_test/embedding_models, nên thư mục ai_service ở trên 2 cấp
PROJECT_FOLDER = os.path.dirname(os.path.dirname(EVALUATION_FOLDER))
sys.path.insert(0, os.path.join(PROJECT_FOLDER, "ai_service"))
# File vector của bài test ghi vào thư mục run_data riêng,
# không đụng log_data thật (phải đặt TRƯỚC khi import config)
os.environ["LOG_DATA_FOLDER"] = os.path.join(EVALUATION_FOLDER, "run_data")

# từ file: ai_service/config.py - tạo thư mục dữ liệu
from config import make_folders

# từ file: ai_service/repositories/recommendation_event_repository.py - nội dung tất cả sự kiện (chỉ đọc)
from repositories.recommendation_event_repository import get_all_event_texts

# từ file: ai_service/services/vector_sync_service.py - tạo vector cho tất cả sự kiện
from services.vector_sync_service import create_all_event_vectors

# từ file: ai_service/ai/... - đổi câu tìm thành vector, tìm trong kho vector (đúng hàm của dịch vụ)
from ai.gemini_embedding import convert_query_to_vector
from ai.event_vector_store import find_nearest_events, find_similar_events

TOP_N = 10


def get_recall_at(ranked_id_list, relevant_id_list, cut):
    # Trong các sự kiện đúng, bao nhiêu phần nằm trong cut kết quả đầu
    found_count = 0
    for event_id in ranked_id_list[:cut]:
        if event_id in relevant_id_list:
            found_count = found_count + 1
    return found_count / len(relevant_id_list)


def get_reciprocal_rank(ranked_id_list, relevant_id_list, cut):
    # 1 / thứ hạng của sự kiện đúng đầu tiên, không có trong cut kết quả đầu thì 0
    for index in range(len(ranked_id_list[:cut])):
        if ranked_id_list[index] in relevant_id_list:
            return 1.0 / (index + 1)
    return 0.0


def get_ndcg_at(ranked_id_list, relevant_id_list, cut):
    # nDCG: điểm của danh sách thật chia cho điểm của danh sách hoàn hảo (mọi sự kiện đúng đứng đầu)
    dcg = 0.0
    for index in range(len(ranked_id_list[:cut])):
        if ranked_id_list[index] in relevant_id_list:
            dcg = dcg + 1.0 / math.log2(index + 2)
    ideal_dcg = 0.0
    for index in range(min(len(relevant_id_list), cut)):
        ideal_dcg = ideal_dcg + 1.0 / math.log2(index + 2)
    return dcg / ideal_dcg


def build_vectors():
    # Tạo vector Gemini cho tất cả sự kiện (đúng hàm của dịch vụ). Trả về list sự kiện
    make_folders()
    create_all_event_vectors()
    return get_all_event_texts()


def evaluate_search(query_list):
    # Chấm cách tìm bằng vector Gemini trên bộ câu hỏi (xếp hạng trên mọi sự kiện, chưa lọc ngưỡng).
    # Trả về ({recall5, mrr10, ndcg10}, thời gian trung vị 1 câu tính bằng ms)
    total = {"recall5": 0.0, "mrr10": 0.0, "ndcg10": 0.0}
    query_time_list = []
    for query_item in query_list:
        start_time = time.time()
        # Gọi Gemini trước để bắt lỗi hết lượt (find_nearest_events gặp lỗi chỉ trả danh sách rỗng).
        # Vector được nhớ lại, nên find_nearest_events ngay sau đó không gọi Gemini lần nữa
        try:
            convert_query_to_vector(query_item["query"])
        except Exception:
            # Gói miễn phí chỉ 100 đoạn chữ / phút: hết lượt thì chờ 1 phút rồi gửi lại
            time.sleep(61)
            start_time = time.time()
            convert_query_to_vector(query_item["query"])
        ranked_id_list = []
        for event_id in find_nearest_events(query_item["query"], 50):
            ranked_id_list.append(event_id)
        query_time_list.append(time.time() - start_time)
        total["recall5"] += get_recall_at(ranked_id_list, query_item["relevant"], 5)
        total["mrr10"] += get_reciprocal_rank(ranked_id_list, query_item["relevant"], TOP_N)
        total["ndcg10"] += get_ndcg_at(ranked_id_list, query_item["relevant"], TOP_N)
    for metric_name in total:
        total[metric_name] = total[metric_name] / len(query_list)
    query_time_list.sort()
    return total, query_time_list[len(query_time_list) // 2] * 1000


def evaluate_related(event_row_list):
    # Với mỗi sự kiện: 5 sự kiện giống nhất (find_similar_events) có bao nhiêu % cùng thể loại
    category_by_id = {}
    for event_row in event_row_list:
        category_by_id[event_row["id"]] = event_row["category_name"]
    total_precision = 0.0
    for event_row in event_row_list:
        top_id_list = list(find_similar_events([event_row["id"]], [1.0]))[:5]
        same_count = 0
        for event_id in top_id_list:
            if category_by_id[event_id] == event_row["category_name"]:
                same_count = same_count + 1
        total_precision = total_precision + same_count / 5
    return total_precision / len(event_row_list)


def main():
    with open(os.path.join(EVALUATION_FOLDER, "search_queries.json"), encoding="utf-8") as file:
        query_list = json.load(file)

    event_row_list = build_vectors()
    result, median_query_ms = evaluate_search(query_list)
    related_precision = evaluate_related(event_row_list)

    # --- In bảng kết quả dạng Markdown (dán thẳng vào báo cáo được) ---
    line_list = [
        f"Model: `gemini-embedding-001` (768 chiều), {len(query_list)} câu tìm kiếm, "
        f"{len(event_row_list)} sự kiện",
        "",
        "| Cách tìm | Recall@5 | MRR@10 | nDCG@10 |",
        "|---|---|---|---|",
        f"| Vector Gemini (đang dùng trong /search) | {round(result['recall5'], 3)} | "
        f"{round(result['mrr10'], 3)} | {round(result['ndcg10'], 3)} |",
        "",
        "Gợi ý liên quan (Precision@5 theo thể loại: trong 5 sự kiện giống nhất có bao nhiêu % "
        f"cùng thể loại): {round(related_precision * 100, 1)}%",
        f"Thời gian 1 câu tìm kiếm (gọi Gemini + tìm trong kho, trung vị): {round(median_query_ms, 1)} ms",
    ]
    report_text = "\n".join(line_list)
    print()
    print(report_text)
    with open(os.path.join(EVALUATION_FOLDER, "result_gemini.md"), "w", encoding="utf-8") as file:
        file.write(report_text + "\n")


if __name__ == "__main__":
    main()
