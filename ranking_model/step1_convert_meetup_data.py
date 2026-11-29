# Đổi bộ dữ liệu Meetup Nashville (Kaggle, giấy phép CC0) sang dạng bảng giống DB của EventHub,
# để phần tạo đặc trưng viết 1 lần, sau này đổi nguồn sang DB EventHub thật thì không phải sửa.
#
#   Meetup (file gốc)              ->  EventHub (bảng)
#   meta-groups.csv: category_*    ->  categories(id, name)
#   meta-events.csv + group        ->  events(id, organizer_id, categories_id, category_name,
#                                             name, start_time)
#                                      (1 nhóm Meetup tổ chức nhiều sự kiện, giống 1 nhà tổ chức)
#   meta-members.csv               ->  users(id, city)
#                                      (BỎ tên, quê, tọa độ: không cần và là dữ liệu cá nhân)
#   rsvps.csv (đăng ký tham gia)   ->  tickets(users_id, events_id)   (đăng ký đi ~ mua vé)
#
# Nguồn: https://www.kaggle.com/datasets/stkbailey/nashville-meetup (CC0: Public Domain)
# Chạy (trong thư mục ranking_model): python step1_convert_meetup_data.py

# thư viện chuẩn Python: os - đường dẫn
import os

# thư viện: pandas - đọc/ghi file CSV dạng bảng
import pandas

# từ file: ranking_config.py - thư mục dữ liệu, múi giờ
from ranking_config import RAW_FOLDER, EVENTHUB_FORMAT_FOLDER, SOURCE_TIMEZONE, LOCAL_TIMEZONE


def read_raw_file(file_name):
    # Đọc 1 file CSV gốc của Meetup
    # hàm thư viện pandas: đọc file CSV thành bảng
    return pandas.read_csv(os.path.join(RAW_FOLDER, file_name))


def convert_to_local_time(time_column):
    # Đổi giờ UTC trong file gốc sang giờ địa phương Nashville,
    # bỏ phần múi giờ (giống cột timestamp của EventHub).
    # Một số dòng chỉ có ngày (không có giờ): coi như 00:00 UTC.
    # hàm thư viện pandas: đọc chuỗi ngày giờ
    # (mỗi dòng có thể khác định dạng nên dùng format="mixed")
    utc_time = pandas.to_datetime(time_column, format="mixed").dt.tz_localize(SOURCE_TIMEZONE)
    # hàm thư viện pandas: đổi múi giờ rồi bỏ thông tin múi giờ
    return utc_time.dt.tz_convert(LOCAL_TIMEZONE).dt.tz_localize(None)


def make_categories(group_table):
    # Bảng categories: mỗi thể loại 1 dòng
    category_table = group_table[["category_id", "category_name"]].drop_duplicates()
    category_table = category_table.rename(columns={"category_id": "id", "category_name": "name"})
    return category_table.sort_values("id")


def make_events(event_table, group_table):
    # Bảng events: nhà tổ chức = nhóm Meetup, thể loại lấy theo nhóm
    group_info = group_table[["group_id", "category_id", "category_name"]]
    # hàm thư viện pandas: nối 2 bảng theo cột group_id (giống JOIN trong SQL)
    joined = event_table.merge(group_info, on="group_id", how="inner")

    result = pandas.DataFrame()
    result["id"] = joined["event_id"]
    result["organizer_id"] = joined["group_id"]
    result["categories_id"] = joined["category_id"]
    result["category_name"] = joined["category_name"]
    result["name"] = joined["name"]
    result["start_time"] = convert_to_local_time(joined["time"])
    return result.drop_duplicates("id").sort_values("start_time")


def make_users(member_table):
    # Bảng users: chỉ giữ id và thành phố
    result = pandas.DataFrame()
    result["id"] = member_table["member_id"]
    result["city"] = member_table["city"]
    return result.drop_duplicates("id")


def make_tickets(rsvp_table, event_id_set):
    # Bảng tickets: ai đăng ký đi sự kiện nào.
    # Bỏ dòng trùng và dòng trỏ tới sự kiện không có trong bảng events
    result = pandas.DataFrame()
    result["users_id"] = rsvp_table["member_id"]
    result["events_id"] = rsvp_table["event_id"]
    result = result.drop_duplicates()
    # hàm thư viện pandas: giữ dòng có events_id nằm trong tập sự kiện
    return result[result["events_id"].isin(event_id_set)]


def main():
    # hàm thư viện os: tạo thư mục đầu ra nếu chưa có
    os.makedirs(EVENTHUB_FORMAT_FOLDER, exist_ok=True)

    group_table = read_raw_file("meta-groups.csv")
    event_table = read_raw_file("meta-events.csv")
    member_table = read_raw_file("meta-members.csv")
    rsvp_table = read_raw_file("rsvps.csv")

    categories = make_categories(group_table)
    events = make_events(event_table, group_table)
    users = make_users(member_table)
    tickets = make_tickets(rsvp_table, set(events["id"]))

    table_by_name = {"categories": categories, "events": events, "users": users, "tickets": tickets}
    for table_name in table_by_name:
        table = table_by_name[table_name]
        # hàm thư viện pandas: ghi bảng ra file CSV
        table.to_csv(os.path.join(EVENTHUB_FORMAT_FOLDER, table_name + ".csv"), index=False)
        print(table_name.ljust(10), str(len(table)).rjust(7), "dòng")


if __name__ == "__main__":
    main()
