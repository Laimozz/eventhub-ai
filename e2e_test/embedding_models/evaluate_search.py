# Đánh giá chất lượng tìm kiếm và gợi ý "liên quan" bằng số liệu.
# Chạy (PostgreSQL phải đang chạy, trong thư mục e2e_test/embedding_models):
#   python evaluate_search.py
#   (muốn so model khác: đặt biến môi trường SEARCH_MODEL_NAME và/hoặc RELATED_MODEL_NAME trước khi chạy)
#
# Tìm kiếm: so 3 cách (chỉ từ khóa, chỉ vector, lai RRF) trên bộ câu hỏi search_queries.json
#   - Recall@5 : trong các sự kiện đúng, bao nhiêu % nằm trong 5 kết quả đầu
#   - MRR@10   : 1 / thứ hạng của sự kiện đúng đầu tiên (trong 10 kết quả đầu), càng gần 1 càng tốt
#   - nDCG@10  : chấm điểm cả danh sách 10 kết quả, sự kiện đúng càng đứng trên càng được nhiều điểm
# Gợi ý "liên quan": với mỗi sự kiện, xem 5 sự kiện giống nhất theo vector có cùng thể loại không (Precision@5).
#   Thể loại KHÔNG được dùng để gợi ý, chỉ dùng làm "đáp án" để chấm xem vector có hiểu nội dung không.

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

# từ file: ai_service/config.py - tên 2 model đang dùng, trọng số RRF đang dùng, có trừ trung bình không
from config import SEARCH_MODEL_NAME, RELATED_MODEL_NAME, SEARCH_VECTOR_WEIGHT, SEARCH_KEYWORD_WEIGHT, RELATED_MEAN_CENTERING
# từ file: ai_service/db.py - lấy nội dung tất cả sự kiện, chạy câu SQL
from db import get_event_texts, run_query
# từ file: ai_service/embedding.py - mã hóa chữ bằng 1 model, ghép thông tin sự kiện thành chữ
from embedding import encode_texts, make_event_text
# từ file: ai_service/vector_store.py - đưa vector vào kho, lấy vector trong 1 ma trận, so vector với 1 ma trận
from vector_store import upsert_vectors, get_row, find_in_matrix
# từ file: ai_service/recommend.py - xếp hạng theo vector, theo từ khóa, gộp RRF
from recommend import rank_by_vector, rank_by_keyword, merge_by_rrf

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
    # Mã hóa tất cả sự kiện bằng model đang chọn, đưa vào kho vector trên RAM. Trả về list sự kiện
    event_row_list = get_event_texts(None)
    text_list = []
    id_list = []
    for event_row in event_row_list:
        text_list.append(make_event_text(event_row))
        id_list.append(event_row["id"])

    start_time = time.time()
    search_matrix = encode_texts(SEARCH_MODEL_NAME, text_list)
    related_matrix = encode_texts(RELATED_MODEL_NAME, text_list)
    upsert_vectors(id_list, search_matrix, related_matrix)
    print("Mã hóa", len(id_list), "sự kiện mất", round(time.time() - start_time, 1), "giây")
    return event_row_list


def evaluate_search(query_list):
    # Chấm 3 cách tìm kiếm trên bộ câu hỏi. Trả về dict: tên cách -> {recall5, mrr10, ndcg10}
    weighted_name = ("Lai RRF có trọng số " + str(int(SEARCH_VECTOR_WEIGHT)) + ":" + str(int(SEARCH_KEYWORD_WEIGHT))
                     + " (đang dùng trong /search)")
    method_name_list = ["Chỉ từ khóa (PostgreSQL full-text)", "Chỉ vector (embedding)", "Lai RRF trọng số 1:1", weighted_name]
    total_by_method = {}
    for method_name in method_name_list:
        total_by_method[method_name] = {"recall5": 0.0, "mrr10": 0.0, "ndcg10": 0.0}

    query_time_list = []
    for query_item in query_list:
        start_time = time.time()
        vector_id_list = rank_by_vector(query_item["query"], 50)
        query_time_list.append(time.time() - start_time)
        keyword_id_list = rank_by_keyword(query_item["query"], 50, False)
        equal_id_list = []
        for pair in merge_by_rrf([vector_id_list, keyword_id_list], [1.0, 1.0]):
            equal_id_list.append(pair[1])
        weighted_id_list = []
        for pair in merge_by_rrf([vector_id_list, keyword_id_list], [SEARCH_VECTOR_WEIGHT, SEARCH_KEYWORD_WEIGHT]):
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
            total["recall5"] = total["recall5"] + get_recall_at(ranked_id_list, query_item["relevant"], 5)
            total["mrr10"] = total["mrr10"] + get_reciprocal_rank(ranked_id_list, query_item["relevant"], TOP_N)
            total["ndcg10"] = total["ndcg10"] + get_ndcg_at(ranked_id_list, query_item["relevant"], TOP_N)

    for method_name in method_name_list:
        for metric_name in total_by_method[method_name]:
            total_by_method[method_name][metric_name] = total_by_method[method_name][metric_name] / len(query_list)

    query_time_list.sort()
    # Bỏ lần đầu (có thời gian khởi động), lấy trung vị
    median_ms = query_time_list[len(query_time_list) // 2] * 1000
    return total_by_method, median_ms


def evaluate_related(event_row_list, use_centered):
    # Với mỗi sự kiện: 5 sự kiện giống nhất theo vector có bao nhiêu % cùng thể loại (thể loại chỉ dùng để chấm).
    # use_centered = True: dùng vector đã trừ trung bình của model gợi ý liên quan, False: dùng vector gốc
    category_by_id = {}
    for event_row in event_row_list:
        category_by_id[event_row["id"]] = event_row["category_name"]

    total_precision = 0.0
    for event_row in event_row_list:
        same_category_count = 0
        checked_count = 0
        matrix_name = "related_raw"
        if use_centered == True:
            matrix_name = "related_centered"
        similar_pair_list = find_in_matrix(matrix_name, get_row(matrix_name, event_row["id"]), 6)
        for similar_pair in similar_pair_list:
            if similar_pair[1] != event_row["id"] and checked_count < 5:
                checked_count = checked_count + 1
                if category_by_id[similar_pair[1]] == event_row["category_name"]:
                    same_category_count = same_category_count + 1
        total_precision = total_precision + same_category_count / 5
    return total_precision / len(event_row_list)


def main():
    with open(os.path.join(EVALUATION_FOLDER, "search_queries.json"), "r", encoding="utf-8") as file:
        query_list = json.load(file)

    print("Model tìm kiếm:", SEARCH_MODEL_NAME, "| model gợi ý liên quan:", RELATED_MODEL_NAME)
    event_row_list = build_vectors()
    result_by_method, median_query_ms = evaluate_search(query_list)
    related_precision_raw = evaluate_related(event_row_list, False)
    related_precision = evaluate_related(event_row_list, True)

    # --- In bảng kết quả dạng Markdown (dán thẳng vào báo cáo được) ---
    line_list = [
        "Model tìm kiếm: `" + SEARCH_MODEL_NAME + "`, model gợi ý liên quan: `" + RELATED_MODEL_NAME + "`, "
        + str(len(query_list)) + " câu tìm kiếm, " + str(len(event_row_list)) + " sự kiện",
        "",
        "| Cách tìm | Recall@5 | MRR@10 | nDCG@10 |",
        "|---|---|---|---|",
    ]
    for method_name in result_by_method:
        result = result_by_method[method_name]
        line_list.append("| " + method_name + " | " + str(round(result["recall5"], 3)) + " | "
                         + str(round(result["mrr10"], 3)) + " | " + str(round(result["ndcg10"], 3)) + " |")
    line_list.append("")
    raw_note = ""
    centered_note = ""
    if RELATED_MEAN_CENTERING == True:
        centered_note = " (đang dùng)"
    else:
        raw_note = " (đang dùng)"
    line_list.append("Gợi ý liên quan (Precision@5 theo thể loại: trong 5 sự kiện giống nhất có bao nhiêu % cùng thể loại):")
    line_list.append("- vector gốc" + raw_note + ": " + str(round(related_precision_raw * 100, 1)) + "%")
    line_list.append("- vector đã trừ trung bình" + centered_note + ": " + str(round(related_precision * 100, 1)) + "%")
    line_list.append("Thời gian mã hóa 1 câu tìm kiếm (trung vị): " + str(round(median_query_ms, 1)) + " ms")

    report_text = "\n".join(line_list)
    print()
    print(report_text)

    safe_model_name = SEARCH_MODEL_NAME.replace("/", "_") + "__" + RELATED_MODEL_NAME.replace("/", "_")
    with open(os.path.join(EVALUATION_FOLDER, "result_" + safe_model_name + ".md"), "w", encoding="utf-8") as file:
        file.write(report_text + "\n")


if __name__ == "__main__":
    main()
