# Đánh giá chất lượng tìm kiếm và gợi ý "liên quan" bằng số liệu.
# Chạy (PostgreSQL phải đang chạy, trong thư mục e2e_test/embedding_models):
#   python evaluate_search.py
#   (muốn so model khác: đặt biến môi trường SEARCH_MODEL_NAME
#   và/hoặc RELATED_MODEL_NAME trước khi chạy)
#
# Tìm kiếm: so 3 cách (chỉ từ khóa, chỉ vector, lai RRF) trên bộ câu hỏi search_queries.json
#   - Recall@5 : trong các sự kiện đúng, bao nhiêu % nằm trong 5 kết quả đầu
#   - MRR@10   : 1 / thứ hạng của sự kiện đúng đầu tiên (trong 10 kết quả đầu), càng gần 1 càng tốt
#   - nDCG@10  : chấm điểm cả danh sách 10 kết quả, sự kiện đúng càng đứng trên càng được nhiều điểm
# Gợi ý "liên quan": với mỗi sự kiện,
# xem 5 sự kiện giống nhất theo vector có cùng thể loại không (Precision@5).
#   Thể loại KHÔNG được dùng để gợi ý,
#   chỉ dùng làm "đáp án" để chấm xem vector có hiểu nội dung không.

# thư viện chuẩn Python: sys - thêm đường dẫn import
import sys

# thư viện chuẩn Python: os - đường dẫn file
import os

# thư viện chuẩn Python: json - đọc bộ câu hỏi
import json

# thư viện chuẩn Python: math - log2 cho nDCG
import math

# thư viện chuẩn Python: time - đo thời gian
import time

EVALUATION_FOLDER = os.path.dirname(os.path.abspath(__file__))
# Thư mục này nằm ở e2e_test/embedding_models, nên thư mục ai_service ở trên 2 cấp
PROJECT_FOLDER = os.path.dirname(os.path.dirname(EVALUATION_FOLDER))
sys.path.insert(0, os.path.join(PROJECT_FOLDER, "ai_service"))
# File vector của bài test ghi vào thư mục run_data riêng,
# không đụng log_data thật (phải đặt TRƯỚC khi import config)
os.environ["LOG_DATA_FOLDER"] = os.path.join(EVALUATION_FOLDER, "run_data")

# thư viện: numpy - ma trận vector (dùng để thử trừ vector trung bình)
import numpy

# từ file: ai_service/config.py - tạo thư mục dữ liệu, tên 2 model đang dùng, trọng số RRF đang dùng
from config import (
    make_folders,
    SEARCH_MODEL_NAME,
    RELATED_MODEL_NAME,
)

# từ file: ai_service/repositories/event_repository.py - lấy nội dung tất cả sự kiện (chỉ đọc)
from repositories.event_repository import get_all_event_texts

# từ file: ai_service/services/vector_sync_service.py
# - tạo vector cho tất cả sự kiện (không đụng hộp thư trong DB)
from services.vector_sync_service import create_all_event_vectors

# từ file: ai_service/ai/vector_store.py - lấy vector của 1 sự kiện
from ai.vector_store import get_event_vector

# từ file: ai_service/services/recommend_service.py - gộp 2 bảng xếp hạng bằng RRF
from services.recommend_service import merge_by_rrf, SEARCH_VECTOR_WEIGHT, SEARCH_KEYWORD_WEIGHT

# từ file: ai_service/ai/... và repositories/... - xếp hạng theo vector, theo từ khóa
from ai.embedding import convert_text_to_vector
from ai.vector_store import find_nearest_events
from repositories.event_repository import search_events_by_keyword


def get_event_ids_by_vector(text, limit):
    # Xếp hạng sự kiện theo độ gần vector giữa câu tìm và nội dung sự kiện (không gian "search")
    text_vector = convert_text_to_vector(text, SEARCH_MODEL_NAME)
    return [pair[1] for pair in find_nearest_events("search", text_vector, limit)]


def get_event_ids_by_keyword(text, limit, only_not_ended):
    # Xếp hạng sự kiện theo chữ khớp (full-text search của PostgreSQL)
    return [row["id"] for row in search_events_by_keyword(text, limit, only_not_ended)]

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
    # Tạo vector cho tất cả sự kiện bằng 2 model đang chọn
    # (đúng hàm của dịch vụ). Trả về list sự kiện
    start_time = time.time()
    make_folders()
    create_all_event_vectors()
    print("Tạo vector mất", round(time.time() - start_time, 1), "giây")
    return get_all_event_texts()


def evaluate_search(query_list):
    # Chấm 3 cách tìm kiếm trên bộ câu hỏi. Trả về dict: tên cách -> {recall5, mrr10, ndcg10}
    weight_text = f"{int(SEARCH_VECTOR_WEIGHT)}:{int(SEARCH_KEYWORD_WEIGHT)}"
    weighted_name = f"Lai RRF có trọng số {weight_text} (đang dùng trong /search)"
    method_name_list = [
        "Chỉ từ khóa (PostgreSQL full-text)",
        "Chỉ vector (embedding)",
        "Lai RRF trọng số 1:1",
        weighted_name,
    ]
    total_by_method = {}
    for method_name in method_name_list:
        total_by_method[method_name] = {"recall5": 0.0, "mrr10": 0.0, "ndcg10": 0.0}

    query_time_list = []
    for query_item in query_list:
        start_time = time.time()
        vector_id_list = get_event_ids_by_vector(query_item["query"], 50)
        query_time_list.append(time.time() - start_time)
        keyword_id_list = get_event_ids_by_keyword(query_item["query"], 50, False)
        equal_id_list = []
        for pair in merge_by_rrf([vector_id_list, keyword_id_list], [1.0, 1.0]):
            equal_id_list.append(pair[1])
        weighted_id_list = []
        for pair in merge_by_rrf(
            [vector_id_list, keyword_id_list], [SEARCH_VECTOR_WEIGHT, SEARCH_KEYWORD_WEIGHT]
        ):
            weighted_id_list.append(pair[1])

        ranked_by_method = {
            method_name_list[0]: keyword_id_list,
            method_name_list[1]: vector_id_list,
            method_name_list[2]: equal_id_list,
            method_name_list[3]: weighted_id_list,
        }
        for method_name in method_name_list:
            ranked_id_list = ranked_by_method[method_name]
            total = total_by_method[method_name]
            total["recall5"] = total["recall5"] + get_recall_at(
                ranked_id_list, query_item["relevant"], 5
            )
            total["mrr10"] = total["mrr10"] + get_reciprocal_rank(
                ranked_id_list, query_item["relevant"], TOP_N
            )
            total["ndcg10"] = total["ndcg10"] + get_ndcg_at(
                ranked_id_list, query_item["relevant"], TOP_N
            )

    for method_name in method_name_list:
        for metric_name in total_by_method[method_name]:
            total_by_method[method_name][metric_name] = total_by_method[method_name][
                metric_name
            ] / len(query_list)

    query_time_list.sort()
    # Bỏ lần đầu (có thời gian khởi động), lấy trung vị
    median_ms = query_time_list[len(query_time_list) // 2] * 1000
    return total_by_method, median_ms


def evaluate_related(event_row_list, use_centered):
    # Với mỗi sự kiện: 5 sự kiện giống nhất theo vector "related" có bao nhiêu % cùng thể loại
    # (thể loại chỉ dùng để chấm).
    # use_centered = True: thử trừ vector trung bình của mọi sự kiện rồi chuẩn hóa lại
    # (mean-centering) trước khi so.
    # Dịch vụ không dùng cách này (với MiniLM nó làm kết quả kém đi), chỉ đo ở đây để so sánh
    id_list = []
    row_list = []
    for event_row in event_row_list:
        id_list.append(event_row["id"])
        row_list.append(get_event_vector("related", event_row["id"]))
    # hàm thư viện numpy: ghép các vector thành ma trận
    matrix = numpy.array(row_list)
    if use_centered == True:
        # hàm thư viện numpy: trừ vector trung bình,
        # rồi chia cho độ dài của từng hàng để độ dài về 1
        matrix = matrix - matrix.mean(axis=0)
        matrix = matrix / numpy.linalg.norm(matrix, axis=1, keepdims=True)
    # hàm thư viện numpy: độ giống cosine của mọi cặp sự kiện
    similarity_matrix = matrix @ matrix.T

    total_precision = 0.0
    for row_number in range(len(id_list)):
        same_category_count = 0
        checked_count = 0
        # hàm thư viện numpy: vị trí các sự kiện xếp từ giống nhất tới ít giống nhất
        for position in numpy.argsort(-similarity_matrix[row_number]):
            if position != row_number and checked_count < 5:
                checked_count = checked_count + 1
                if (
                    event_row_list[position]["category_name"]
                    == event_row_list[row_number]["category_name"]
                ):
                    same_category_count = same_category_count + 1
        total_precision = total_precision + same_category_count / 5
    return total_precision / len(id_list)


def main():
    with open(
        os.path.join(EVALUATION_FOLDER, "search_queries.json"), "r", encoding="utf-8"
    ) as file:
        query_list = json.load(file)

    print("Model tìm kiếm:", SEARCH_MODEL_NAME, "| model gợi ý liên quan:", RELATED_MODEL_NAME)
    event_row_list = build_vectors()
    result_by_method, median_query_ms = evaluate_search(query_list)
    related_precision_raw = evaluate_related(event_row_list, False)
    related_precision = evaluate_related(event_row_list, True)

    # --- In bảng kết quả dạng Markdown (dán thẳng vào báo cáo được) ---
    line_list = [
        f"Model tìm kiếm: `{SEARCH_MODEL_NAME}`, model gợi ý liên quan: `{RELATED_MODEL_NAME}`, "
        f"{len(query_list)} câu tìm kiếm, {len(event_row_list)} sự kiện",
        "",
        "| Cách tìm | Recall@5 | MRR@10 | nDCG@10 |",
        "|---|---|---|---|",
    ]
    for method_name in result_by_method:
        result = result_by_method[method_name]
        recall5 = round(result["recall5"], 3)
        mrr10 = round(result["mrr10"], 3)
        ndcg10 = round(result["ndcg10"], 3)
        line_list.append(f"| {method_name} | {recall5} | {mrr10} | {ndcg10} |")
    line_list.append("")
    raw_note = " (đang dùng)"
    centered_note = " (chỉ để so sánh)"
    line_list.append(
        "Gợi ý liên quan (Precision@5 theo thể loại: "
        "trong 5 sự kiện giống nhất có bao nhiêu % cùng thể loại):"
    )
    line_list.append(
        "- vector gốc" + raw_note + ": " + str(round(related_precision_raw * 100, 1)) + "%"
    )
    centered_percent = round(related_precision * 100, 1)
    line_list.append(f"- vector đã trừ trung bình{centered_note}: {centered_percent}%")
    line_list.append(
        "Thời gian mã hóa 1 câu tìm kiếm (trung vị): " + str(round(median_query_ms, 1)) + " ms"
    )

    report_text = "\n".join(line_list)
    print()
    print(report_text)

    safe_model_name = (
        SEARCH_MODEL_NAME.replace("/", "_") + "__" + RELATED_MODEL_NAME.replace("/", "_")
    )
    with open(
        os.path.join(EVALUATION_FOLDER, "result_" + safe_model_name + ".md"), "w", encoding="utf-8"
    ) as file:
        file.write(report_text + "\n")


if __name__ == "__main__":
    main()
