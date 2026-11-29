# Tạo bảng đặc trưng để train model xếp hạng, từ các bảng dạng EventHub (events, tickets) do
# step1_convert_meetup_data.py tạo ra.
#
# Cách tạo 1 "lần gợi ý" (giống lúc user mở trang chủ EventHub):
#   - Cứ SNAPSHOT_EVERY_DAYS ngày lấy 1 thời điểm gợi ý T.
#   - Ứng viên: các sự kiện diễn ra trong CANDIDATE_HORIZON_DAYS ngày tới tính từ T.
#   - Mẫu dương (label = 1): ứng viên mà user có đăng ký đi.
#     Mẫu âm (label = 0): lấy ngẫu nhiên NEGATIVES_PER_GROUP ứng viên user không đăng ký.
#   - Mỗi (user, T) là 1 nhóm: model học cách xếp mẫu dương lên trên mẫu âm TRONG CÙNG nhóm.
#   - Lịch sử của user = các sự kiện user đã đăng ký và đã diễn ra TRƯỚC T
#   (không nhìn trước tương lai).
#
# 8 đặc trưng (đều tính được trên DB EventHub thật, cột tương ứng ghi ở FEATURE_NAME_LIST bên dưới).
# Chạy (trong thư mục ranking_model, sau step1_convert_meetup_data.py): python
# step2_build_features.py

# thư viện chuẩn Python: os - đường dẫn
import os

# thư viện chuẩn Python: sys - thêm đường dẫn import
import sys

# thư viện chuẩn Python: time - đo thời gian chạy
import time

# thư viện: numpy - tính toán trên mảng số (vector, tích vô hướng)
import numpy

# thư viện: pandas - đọc/ghi bảng
import pandas

# từ file: ranking_config.py - thư mục dữ liệu và các con số khi tạo đặc trưng
from ranking_config import (
    PROJECT_FOLDER,
    EVENTHUB_FORMAT_FOLDER,
    FEATURE_FOLDER,
    SNAPSHOT_EVERY_DAYS,
    WARMUP_DAYS,
    CANDIDATE_HORIZON_DAYS,
    NEGATIVES_PER_GROUP,
    MAX_POSITIVES_PER_GROUP,
    FAVORITE_EVENT_COUNT,
    RANDOM_SEED,
)

sys.path.insert(0, os.path.join(PROJECT_FOLDER, "ai_service"))
# từ file: ai_service/ai/embedding.py - nạp model embedding, tiền tố, ghép nội dung sự kiện thành
# chữ (dùng lại đúng hàm của EventHub)
from ai.embedding import get_model, get_prefix, make_event_text

# từ file: ai_service/config.py - tên model gợi ý liên quan
from config import RELATED_MODEL_NAME

SECONDS_PER_DAY = 86400

# Tên đặc trưng                ý nghĩa
#                              lấy từ đâu trên DB EventHub
FEATURE_NAME_LIST = [
    # còn bao nhiêu ngày đến sự kiện                            events.start_time
    "days_until_event",
    # sự kiện rơi vào thứ 7 / chủ nhật                         events.start_time
    "is_weekend",
    # ln(1 + số người khác đăng ký sự kiện)                     đếm tickets
    "popularity",
    # tỷ lệ sự kiện trong lịch sử có cùng thể loại              events.categories_id
    "category_match_rate",
    # cosine lớn nhất với 3 sự kiện gần nhất user đã đăng ký   vector embedding
    "content_similarity",
    # user đã đăng ký bao nhiêu sự kiện                         đếm tickets
    "user_history_count",
    # user đã đi bao nhiêu sự kiện của cùng nhà tổ chức         events.organizer_id
    "same_organizer_count",
    # user hoạt động được bao lâu (từ sự kiện đầu tiên)        tickets + events
    "days_since_first_event",
]
VECTOR_FILE_NAME = "event_vectors.npz"


def read_table(table_name):
    # Đọc 1 bảng dạng EventHub
    # hàm thư viện pandas: đọc file CSV, cột start_time đọc thành ngày giờ
    if table_name == "events":
        return pandas.read_csv(
            os.path.join(EVENTHUB_FORMAT_FOLDER, "events.csv"), parse_dates=["start_time"]
        )
    return pandas.read_csv(os.path.join(EVENTHUB_FORMAT_FOLDER, table_name + ".csv"))


def get_event_vectors(events):
    # Vector của mọi sự kiện bằng đúng model "liên quan" của EventHub.
    # Tính 1 lần rồi lưu file, lần sau đọc lại
    vector_path = os.path.join(FEATURE_FOLDER, VECTOR_FILE_NAME)
    if os.path.exists(vector_path):
        # hàm thư viện numpy: đọc file .npz
        saved = numpy.load(vector_path)
        return saved["vectors"]

    text_list = []
    for event_row in events.to_dict("records"):
        event_row["guests"] = None
        event_row["description"] = None
        text_list.append(get_prefix(RELATED_MODEL_NAME) + make_event_text(event_row))

    start_time = time.time()
    model = get_model(RELATED_MODEL_NAME)
    # hàm thư viện sentence-transformers: đổi nhiều đoạn chữ thành vector 1 lần
    # (nhanh hơn từng câu), chuẩn hóa độ dài = 1
    vectors = model.encode(
        text_list,
        batch_size=128,
        normalize_embeddings=True,
        convert_to_numpy=True,
        show_progress_bar=True,
    )
    print(
        "Đã tạo vector cho",
        len(text_list),
        "sự kiện trong",
        round(time.time() - start_time, 1),
        "giây",
    )
    # hàm thư viện numpy: lưu mảng ra file .npz
    numpy.savez(vector_path, vectors=vectors)
    return vectors


def make_user_history(tickets, events):
    # Với mỗi user: danh sách sự kiện đã đăng ký,
    # sắp theo giờ diễn ra (để cắt "trước T" bằng tìm nhị phân)
    # hàm thư viện pandas: nối tickets với events để biết giờ, thể loại, nhà tổ chức của từng vé
    joined = tickets.merge(events, left_on="events_id", right_on="id", how="inner")
    joined = joined.sort_values(["users_id", "start_time"])

    history_by_user = {}
    # hàm thư viện pandas: chia bảng theo từng user
    for user_id, user_rows in joined.groupby("users_id"):
        history_by_user[user_id] = {
            "event_index": user_rows["event_index"].to_numpy(),
            "time": user_rows["start_seconds"].to_numpy(),
            "category": user_rows["categories_id"].to_numpy(),
            "organizer": user_rows["organizer_id"].to_numpy(),
        }
    return history_by_user


def compute_feature_row(history, past_count, event_index, snapshot_seconds, event_info, vectors):
    # Tính 8 đặc trưng cho 1 cặp (user, sự kiện ứng viên) tại thời điểm snapshot_seconds
    past_category = history["category"][:past_count]
    past_organizer = history["organizer"][:past_count]
    recent_event_index = history["event_index"][
        max(0, past_count - FAVORITE_EVENT_COUNT) : past_count
    ]

    # hàm thư viện numpy: tích vô hướng giữa các vector
    # (đã chuẩn hóa nên = cosine), lấy giá trị lớn nhất
    similarity = float(numpy.max(vectors[recent_event_index] @ vectors[event_index]))
    # hàm thư viện numpy: đếm số phần tử bằng nhau
    same_category_count = int(numpy.sum(past_category == event_info["category"][event_index]))
    same_organizer_count = int(numpy.sum(past_organizer == event_info["organizer"][event_index]))

    return [
        round((event_info["start_seconds"][event_index] - snapshot_seconds) / SECONDS_PER_DAY, 2),
        int(event_info["is_weekend"][event_index]),
        # đổi sang ln(1 + x) ở bước cuối
        round(float(event_info["popularity_count"][event_index]), 0),
        round(same_category_count / past_count, 3),
        round(similarity, 3),
        past_count,
        same_organizer_count,
        round((snapshot_seconds - history["time"][0]) / SECONDS_PER_DAY, 1),
    ]


def build_rows_for_snapshot(
    snapshot_seconds, event_info, history_by_user, vectors, random_generator
):
    # Tạo các dòng (mẫu dương + mẫu âm) cho tất cả user tại 1 thời điểm gợi ý
    end_seconds = snapshot_seconds + CANDIDATE_HORIZON_DAYS * SECONDS_PER_DAY
    start_seconds_array = event_info["start_seconds"]
    # hàm thư viện numpy: lấy vị trí các sự kiện diễn ra trong khoảng [T, T + 14 ngày)
    candidate_index_array = numpy.where(
        (start_seconds_array >= snapshot_seconds) & (start_seconds_array < end_seconds)
    )[0]
    if len(candidate_index_array) <= NEGATIVES_PER_GROUP:
        return []

    # --- Giai đoạn 1: lọc ra các user có lịch sử trước T và có đăng ký ít nhất 1 ứng viên ---
    group_list = []
    for user_id in history_by_user:
        history = history_by_user[user_id]
        # hàm thư viện numpy: tìm nhị phân số sự kiện diễn ra trước T (mảng time đã sắp xếp)
        past_count = int(numpy.searchsorted(history["time"], snapshot_seconds, side="left"))
        future_count = (
            int(numpy.searchsorted(history["time"], end_seconds, side="left")) - past_count
        )
        if past_count == 0 or future_count == 0:
            continue
        group_list.append([user_id, past_count, future_count])

    # --- Giai đoạn 2: với mỗi user, lấy mẫu dương / mẫu âm rồi tính đặc trưng ---
    row_list = []
    for group in group_list:
        user_id = group[0]
        past_count = group[1]
        future_count = group[2]
        history = history_by_user[user_id]

        positive_index_array = history["event_index"][past_count : past_count + future_count]
        if len(positive_index_array) > MAX_POSITIVES_PER_GROUP:
            # hàm thư viện numpy: chọn ngẫu nhiên không lặp lại
            positive_index_array = random_generator.choice(
                positive_index_array, MAX_POSITIVES_PER_GROUP, replace=False
            )
        # hàm thư viện numpy: các ứng viên user không đăng ký
        negative_pool = numpy.setdiff1d(candidate_index_array, history["event_index"])
        negative_index_array = random_generator.choice(
            negative_pool, NEGATIVES_PER_GROUP, replace=False
        )

        group_id = str(user_id) + "_" + str(int(snapshot_seconds))
        label_and_index_list = []
        for event_index in positive_index_array:
            label_and_index_list.append([1, event_index])
        for event_index in negative_index_array:
            label_and_index_list.append([0, event_index])

        for label_and_index in label_and_index_list:
            label = label_and_index[0]
            event_index = label_and_index[1]
            feature_list = compute_feature_row(
                history, past_count, event_index, snapshot_seconds, event_info, vectors
            )
            # Độ phổ biến không tính chính user này
            # (nếu không, mẫu dương luôn được +1, model học "ăn gian")
            if label == 1:
                feature_list[2] = feature_list[2] - 1
            # id sự kiện Meetup có cái là số, có cái là chữ (sự kiện lặp lại), nên giữ dạng chuỗi
            row_list.append(
                [group_id, user_id, str(event_info["id"][event_index]), label] + feature_list
            )
    return row_list


def main():
    # hàm thư viện os: tạo thư mục đầu ra
    os.makedirs(FEATURE_FOLDER, exist_ok=True)
    events = read_table("events").reset_index(drop=True)
    tickets = read_table("tickets")

    # --- Thông tin từng sự kiện, đánh số theo vị trí trong bảng events (event_index) ---
    events["event_index"] = numpy.arange(len(events))
    # hàm thư viện pandas: đổi ngày giờ sang số giây kể từ 1970 (dễ so sánh, tìm nhị phân).
    # Không dùng astype("int64") vì pandas 3 lưu theo micro giây, pandas 2 lưu theo nano giây
    events["start_seconds"] = (
        (events["start_time"] - pandas.Timestamp("1970-01-01")).dt.total_seconds().astype("int64")
    )
    # hàm thư viện pandas: đếm số vé của từng sự kiện
    ticket_count = tickets.groupby("events_id").size()
    event_info = {
        "id": events["id"].to_numpy(),
        "start_seconds": events["start_seconds"].to_numpy(),
        # hàm thư viện pandas: thứ trong tuần (0 = thứ 2 ... 5 = thứ 7, 6 = chủ nhật)
        "is_weekend": (events["start_time"].dt.dayofweek >= 5).to_numpy(),
        "category": events["categories_id"].to_numpy(),
        "organizer": events["organizer_id"].to_numpy(),
        # hàm thư viện pandas: lấy số vé theo id sự kiện, sự kiện không có vé thì 0
        "popularity_count": events["id"].map(ticket_count).fillna(0).to_numpy(),
    }
    vectors = get_event_vectors(events)
    history_by_user = make_user_history(tickets, events)

    # --- Các thời điểm gợi ý ---
    first_seconds = int(events["start_seconds"].min()) + WARMUP_DAYS * SECONDS_PER_DAY
    last_seconds = int(events["start_seconds"].max()) - CANDIDATE_HORIZON_DAYS * SECONDS_PER_DAY
    # hàm thư viện numpy: tạo dãy số cách đều
    snapshot_list = numpy.arange(first_seconds, last_seconds, SNAPSHOT_EVERY_DAYS * SECONDS_PER_DAY)

    # hàm thư viện numpy: bộ sinh số ngẫu nhiên có hạt giống cố định
    random_generator = numpy.random.default_rng(RANDOM_SEED)
    start_time = time.time()
    all_row_list = []
    for snapshot_seconds in snapshot_list:
        all_row_list.extend(
            build_rows_for_snapshot(
                int(snapshot_seconds), event_info, history_by_user, vectors, random_generator
            )
        )
    print(
        "Đã tạo",
        len(all_row_list),
        "dòng từ",
        len(snapshot_list),
        "thời điểm gợi ý trong",
        round(time.time() - start_time, 1),
        "giây",
    )

    column_list = ["group_id", "user_id", "event_id", "label"] + FEATURE_NAME_LIST
    feature_table = pandas.DataFrame(all_row_list, columns=column_list)
    # hàm thư viện numpy: ln(1 + x), để sự kiện 100 người không lấn át hoàn toàn sự kiện 10 người
    feature_table["popularity"] = numpy.log1p(feature_table["popularity"]).round(2)
    # hàm thư viện pandas: thời điểm gợi ý (để chia train / test theo thời gian)
    feature_table["snapshot_time"] = pandas.to_datetime(
        feature_table["group_id"].str.split("_").str[1].astype("int64"), unit="s"
    )
    # hàm thư viện pandas: ghi bảng ra file CSV nén gzip
    feature_table.to_csv(os.path.join(FEATURE_FOLDER, "features.csv.gz"), index=False)

    print("Số nhóm (user, thời điểm):", feature_table["group_id"].nunique())
    print("Tỷ lệ mẫu dương:", round(feature_table["label"].mean(), 3))


if __name__ == "__main__":
    main()
