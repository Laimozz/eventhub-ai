# Chạy: python worker.py
# Chỉ mở 1 cửa sổ worker. Chương trình tự bật NUMBER_OF_PART thread,
# thread số N chỉ xử lý file trong thư mục part_N (user_id chia NUMBER_OF_PART dư N).
# Log user KHÔNG ghi vào DB: worker đọc lô log rồi cập nhật file điểm yêu thích score/user_<id>.json

# thư viện chuẩn Python: os - làm việc với file và đường dẫn
import os
# thư viện chuẩn Python: threading - tạo thread
import threading
# thư viện chuẩn Python: time - cho thread nghỉ khi không có việc
import time
# thư viện chuẩn Python: json - đổi chuỗi trong file thành dict
import json
# từ file: config.py - số phần chia, thư mục pending/done, thời gian nghỉ, hàm make_folders (tạo thư mục)
from config import NUMBER_OF_PART, PENDING_FOLDER, DONE_FOLDER, WORKER_SLEEP_SECONDS, make_folders
# từ file: score.py - đọc/ghi file điểm của user, áp dụng log vào điểm, xóa điểm quá nhỏ
from score import load_user_data, save_user_data, apply_logs_to_user, remove_small_scores


def update_scores_from_log_list(log_list, file_name):
    # Cập nhật file điểm cho từng user có trong lô log này

    # --- Bước 1: gom log theo user_id (giữ nguyên thứ tự thời gian) ---
    user_log_dict = {}
    for log_data in log_list:
        user_id = log_data["user_id"]
        if user_id not in user_log_dict:
            user_log_dict[user_id] = []
        user_log_dict[user_id].append(log_data)

    # --- Bước 2: mỗi user đọc file điểm 1 lần, áp dụng hết log, ghi lại 1 lần ---
    now_time = time.time()
    for user_id in user_log_dict:
        user_data = load_user_data(user_id)

        # Nếu lô này đã được áp dụng cho user (worker từng bị tắt giữa chừng) thì bỏ qua, tránh cộng điểm 2 lần
        # Tên file lô có dạng batch_<thời gian ns>.batch nên so sánh chuỗi là so sánh thời gian
        if user_data["last_batch_name"] < file_name:
            apply_logs_to_user(user_data, user_log_dict[user_id])
            remove_small_scores(user_data, now_time)
            user_data["last_batch_name"] = file_name
            save_user_data(user_data)


def worker_loop(part_number):
    # Việc của 1 thread: chỉ xử lý file trong part_{part_number}
    pending_part_folder = os.path.join(PENDING_FOLDER, "part_" + str(part_number))
    done_part_folder = os.path.join(DONE_FOLDER, "part_" + str(part_number))
    thread_name = "thread " + str(part_number)

    while True:
        # --- Giai đoạn 1: lọc ra các file .batch đang chờ ---
        # hàm thư viện os: lấy tên tất cả file trong thư mục
        all_name_list = os.listdir(pending_part_folder)

        batch_name_list = []
        for name in all_name_list:
            # Bỏ file .tmp (đang ghi dở), chỉ lấy file .batch (đã ghi xong)
            if name.endswith(".batch"):
                batch_name_list.append(name)

        # Sắp xếp theo tên để xử lý file cũ trước
        batch_name_list.sort()

        # --- Giai đoạn 2: xử lý từng file đã lọc ---
        if len(batch_name_list) == 0:
            # Không có việc thì nghỉ rồi hỏi lại
            time.sleep(WORKER_SLEEP_SECONDS)
        else:
            for file_name in batch_name_list:
                file_path = os.path.join(pending_part_folder, file_name)

                # Đọc file: mỗi dòng là 1 log
                log_list = []
                with open(file_path, "r", encoding="utf-8") as file:
                    for line in file:
                        line = line.strip()
                        if line != "":
                            # hàm thư viện json: đổi 1 dòng chữ thành dict
                            log_data = json.loads(line)
                            log_list.append(log_data)

                # ===== Cập nhật điểm yêu thích (không ghi DB) =====
                update_scores_from_log_list(log_list, file_name)
                print(thread_name, "xử lý", len(log_list), "log từ file", file_name)
                # ==================================================

                # Xử lý xong thì chuyển file sang thư mục done
                done_path = os.path.join(done_part_folder, file_name)
                # hàm thư viện os: chuyển file sang thư mục khác
                os.replace(file_path, done_path)


# ====== Chạy chương trình ======
if __name__ == "__main__":
    make_folders()

    # Bật NUMBER_OF_PART thread, mỗi thread lo 1 phần
    for part_number in range(NUMBER_OF_PART):
        # hàm thư viện threading: tạo thread chạy hàm worker_loop với tham số part_number
        # daemon=True: tắt chương trình thì thread tự tắt theo
        one_thread = threading.Thread(target=worker_loop, args=(part_number,), daemon=True)
        # hàm thư viện threading: bắt đầu chạy thread
        one_thread.start()

    print("Đã bật", NUMBER_OF_PART, "thread xử lý log. Bấm Ctrl+C để dừng.")

    # Luồng chính ngồi chờ để chương trình không thoát (thread chạy nền sẽ tự làm việc)
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        print("Đã dừng worker")
