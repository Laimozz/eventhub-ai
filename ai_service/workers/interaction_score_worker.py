# Chạy (trong thư mục ai_service): python -m workers.interaction_score_worker
# Chỉ mở 1 cửa sổ worker. Chương trình tự bật NUMBER_OF_PART thread,
# thread số N chỉ xử lý file trong thư mục part_N (user_id chia NUMBER_OF_PART dư N).
# Log thô của user KHÔNG ghi vào DB: worker đọc lô log, tính điểm trên RAM,
# cứ SCORE_SAVE_SECONDS giây ghi điểm đã tổng hợp vào DB 1 lần (bảng user_event_scores)

# thư viện chuẩn Python: os - làm việc với file và đường dẫn
import os

# thư viện chuẩn Python: threading - tạo thread
import threading

# thư viện chuẩn Python: time - cho thread nghỉ khi không có việc
import time

# thư viện chuẩn Python: json - đổi chuỗi trong file thành dict
import json

# thư viện chuẩn Python: typing - TextIO (kiểu của file chữ đang mở)
from typing import TextIO

# thư viện: psycopg2 - bắt lỗi DB khi ghi điểm (để thread không chết)
import psycopg2

# từ file: config.py - số phần chia, thư mục pending/done, chu kỳ ghi điểm, hàm make_folders
from config import (
    NUMBER_OF_PART,
    PENDING_FOLDER,
    DONE_FOLDER,
    SCORE_SAVE_SECONDS,
    LOG_PRINT_ENABLED,
    make_folders,
)

# từ file: dto/interaction_log_dto.py, models/user_score_model.py - cấu trúc 1 log, cấu trúc điểm user
from dto.interaction_log_dto import ActionLog, ShowLog
from models.user_score_model import UserScoreState

# từ file: services/interaction_score_service.py - đọc / ghi điểm nhiều user,
# cập nhật điểm từ log
from services.interaction_score_service import (
    read_many_user_scores,
    save_many_user_scores,
    update_user_with_logs,
)

# từ file: workers/interaction_log_printer.py - tính điểm và in từng log ra màn hình cho dễ đọc khi trình bày
from workers.interaction_log_printer import update_user_and_describe, print_batch

# từ file: repositories/interaction_score_repository.py - tạo bảng điểm nếu chưa có (gọi 1 lần lúc bật)
from repositories.interaction_score_repository import create_score_tables

# ====== Hằng số chỉ dùng trong file này ======
WORKER_SLEEP_SECONDS = 1  # thread nghỉ bao lâu khi không có file để xử lý
# Mỗi thread worker giữ điểm của các user đã đọc trên RAM (không phải đọc lại DB mỗi lần).
# Quá bấy nhiêu user thì xóa bớt RAM, lần sau đọc lại từ DB.
USER_CACHE_MAX_SIZE = 20000
# 1 file lô in tối đa bấy nhiêu log, phần còn lại vẫn tính điểm bình thường nhưng không in
LOG_PRINT_MAX_PER_BATCH = 30


def update_scores_from_batch(
    log_list: list[ActionLog | ShowLog],
    file_name: str,
    user_state_by_id: dict[int, UserScoreState],
    saved_row_by_user: dict[int, dict],
    changed_user_set: set[int],
) -> None:
    # Tính điểm từ 1 lô log vào user_state_by_id (điểm nằm trên RAM, CHƯA ghi DB).
    # Ghi DB để sau, gom nhiều lô 1 lần (hàm save_user_cache).
    # Nhận: các log của 1 file lô, tên file lô, điểm các user trên RAM,
    #       các dòng điểm đã có trong DB, danh sách user vừa đổi điểm
    # Trả về: không trả gì, sửa thẳng vào user_state_by_id, saved_row_by_user, changed_user_set

    # --- Bước 1: gom log theo user_id (giữ nguyên thứ tự thời gian) ---
    user_log_dict: dict[int, list[ActionLog | ShowLog]] = {}  # {user_id: các log của user}
    log_data: ActionLog | ShowLog
    for log_data in log_list:
        user_id: int = log_data["user_id"]
        if user_id not in user_log_dict:
            user_log_dict[user_id] = []
        user_log_dict[user_id].append(log_data)

    # --- Bước 2: user nào chưa có trên RAM thì đọc điểm từ DB (1 lần cho tất cả user đó) ---
    missing_user_id_list: list[int] = []
    for user_id in user_log_dict:
        if user_id not in user_state_by_id:
            missing_user_id_list.append(user_id)
    if len(missing_user_id_list) > 0:
        user_state_by_id.update(read_many_user_scores(missing_user_id_list, saved_row_by_user))

    # --- Bước 3: tính hết log của lô này cho từng user ---
    # Bật LOG_PRINT_ENABLED thì vừa tính vừa ghi lại lời giải thích để in (workers/interaction_log_printer.py)
    print_line_list: list[str] = []
    print_budget_count: int = LOG_PRINT_MAX_PER_BATCH
    for user_id in user_log_dict:
        user_data: UserScoreState = user_state_by_id[user_id]

        # Nếu lô này đã được tính cho user rồi
        # (worker từng bị tắt giữa chừng) thì bỏ qua, tránh cộng điểm 2 lần.
        # Tên file lô có dạng batch_<thời gian>.batch nên so sánh tên là so sánh thời gian
        if user_data["last_batch_name"] < file_name:
            if LOG_PRINT_ENABLED == True:
                printed_count: int
                line_list: list[str]
                line_list, printed_count = update_user_and_describe(
                    user_data, user_log_dict[user_id], print_budget_count
                )
                print_line_list.extend(line_list)
                print_budget_count = print_budget_count - printed_count
            else:
                update_user_with_logs(user_data, user_log_dict[user_id])
            user_data["last_batch_name"] = file_name
            changed_user_set.add(user_id)

    # --- Bước 4: in khối log của file lô này ---
    if LOG_PRINT_ENABLED == True and len(print_line_list) > 0:
        if print_budget_count <= 0:
            print_line_list.append(
                f"(1 file lô chỉ in tối đa {LOG_PRINT_MAX_PER_BATCH} log,"
                " các log còn lại vẫn được tính điểm)"
            )
        print_batch(file_name, len(log_list), len(user_log_dict), print_line_list)


def save_user_cache(
    user_state_by_id: dict[int, UserScoreState],
    saved_row_by_user: dict[int, dict],
    changed_user_set: set[int],
    waiting_batch_list: list[str],
    pending_part_folder: str,
    done_part_folder: str,
) -> int:
    # Ghi điểm của các user vừa đổi vào DB (1 giao dịch),
    # xong mới chuyển các file lô đã tính sang thư mục done.
    # Nếu worker bị tắt trước bước này thì file lô vẫn còn trong pending,
    # lần chạy sau tính lại (không mất log).
    # Nhận: điểm các user trên RAM, các dòng điểm đã có trong DB, danh sách user vừa đổi điểm,
    #       các file lô đã tính, thư mục pending và done của phần này
    # Trả về: số dòng điểm đã ghi vào DB

    # --- Bước 1: ghi điểm của các user vừa đổi vào DB ---
    user_data_list: list[UserScoreState] = []
    user_id: int
    for user_id in changed_user_set:
        user_data_list.append(user_state_by_id[user_id])
    written_row_count: int = save_many_user_scores(user_data_list, saved_row_by_user, time.time())

    # --- Bước 2: chuyển các file lô đã tính sang done ---
    file_name: str
    for file_name in waiting_batch_list:
        file_path: str = os.path.join(pending_part_folder, file_name)
        done_path: str = os.path.join(done_part_folder, file_name)
        # hàm thư viện os: chuyển file sang thư mục khác
        os.replace(file_path, done_path)
    return written_row_count


def worker_loop(part_number: int) -> None:
    # Việc của 1 thread: chỉ xử lý file trong part_{part_number}
    pending_part_folder: str = os.path.join(PENDING_FOLDER, "part_" + str(part_number))
    done_part_folder: str = os.path.join(DONE_FOLDER, "part_" + str(part_number))
    thread_name: str = "thread " + str(part_number)

    user_state_by_id: dict[int, UserScoreState] = (
        {}
    )  # điểm của các user trên RAM (giữ lại giữa các lần ghi, đỡ phải đọc DB)
    saved_row_by_user: dict[int, dict] = (
        {}
    )  # các dòng điểm của từng user đang có trong DB (để biết dòng nào đổi)
    changed_user_set: set[int] = set()  # các user đã đổi điểm nhưng chưa ghi DB
    waiting_batch_list: list[str] = (
        []
    )  # các file lô đã tính vào user_state_by_id nhưng chưa chuyển sang done
    last_save_time: float = time.time()

    while True:
        # --- Giai đoạn 1: lọc ra các file .batch đang chờ
        # (bỏ file .tmp đang ghi dở và file đã tính rồi) ---
        # hàm thư viện os: lấy tên tất cả file trong thư mục
        all_name_list: list[str] = os.listdir(pending_part_folder)
        batch_name_list: list[str] = []
        batch_file_name: str
        for batch_file_name in all_name_list:
            if batch_file_name.endswith(".batch"):
                if batch_file_name not in waiting_batch_list:
                    batch_name_list.append(batch_file_name)
        # Sắp xếp theo tên để xử lý file cũ trước
        batch_name_list.sort()

        # --- Giai đoạn 2: tính điểm từng file vào RAM ---
        file_name: str
        for file_name in batch_name_list:
            log_list: list[ActionLog | ShowLog] = []
            batch_file: TextIO
            with open(
                os.path.join(pending_part_folder, file_name), "r", encoding="utf-8"
            ) as batch_file:
                line_text: str
                for line_text in batch_file:
                    line_text = line_text.strip()
                    if line_text != "":
                        # hàm thư viện json: đổi 1 dòng chữ thành dict
                        log_list.append(json.loads(line_text))
            update_scores_from_batch(
                log_list, file_name, user_state_by_id, saved_row_by_user, changed_user_set
            )
            waiting_batch_list.append(file_name)

        # --- Giai đoạn 3: cứ SCORE_SAVE_SECONDS giây ghi điểm vào DB 1 lần ---
        if len(waiting_batch_list) > 0 and time.time() - last_save_time >= SCORE_SAVE_SECONDS:
            try:
                written_row_count: int = save_user_cache(
                    user_state_by_id,
                    saved_row_by_user,
                    changed_user_set,
                    waiting_batch_list,
                    pending_part_folder,
                    done_part_folder,
                )
                print(
                    f"» [{thread_name}] Đã lưu vào DB: {written_row_count} dòng điểm"
                    f" của {len(changed_user_set)} user, từ {len(waiting_batch_list)} file lô",
                    flush=True,
                )
                # Quá nhiều user trên RAM thì xóa bớt, lần sau đọc lại từ DB
                if len(user_state_by_id) > USER_CACHE_MAX_SIZE:
                    user_state_by_id = {}
                    saved_row_by_user = {}
            except (OSError, psycopg2.Error) as error:
                # Có lỗi thì KHÔNG để thread chết: bỏ điểm trên RAM (lần sau đọc lại từ DB),
                # để nguyên file lô trong pending, lần sau tính lại.
                # Lô nào DB đã lưu xong thì lần sau tự bỏ qua nhờ last_batch_name,
                # nên không bị cộng 2 lần.
                print(thread_name, "lỗi khi ghi điểm:", error, "- sẽ thử lại", flush=True)
                user_state_by_id = {}
                saved_row_by_user = {}
            changed_user_set = set()
            waiting_batch_list = []
            last_save_time = time.time()

        if len(batch_name_list) == 0:
            # Không có file mới thì nghỉ rồi hỏi lại
            time.sleep(WORKER_SLEEP_SECONDS)


# ====== Chạy chương trình ======
if __name__ == "__main__":
    make_folders()
    # Tạo bảng điểm trong DB nếu chưa có
    create_score_tables()

    # Bật NUMBER_OF_PART thread, mỗi thread lo 1 phần
    for part_number in range(NUMBER_OF_PART):
        # hàm thư viện threading: tạo thread chạy hàm worker_loop với tham số part_number
        # daemon=True: tắt chương trình thì thread tự tắt theo
        one_thread = threading.Thread(
            target=worker_loop,
            args=(part_number,),
            daemon=True,
        )
        # hàm thư viện threading: bắt đầu chạy thread
        one_thread.start()

    print("Đã bật", NUMBER_OF_PART, "thread xử lý log. Bấm Ctrl+C để dừng.")

    # Luồng chính ngồi chờ để chương trình không thoát (thread chạy nền sẽ tự làm việc)
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        print("Đã dừng worker")
