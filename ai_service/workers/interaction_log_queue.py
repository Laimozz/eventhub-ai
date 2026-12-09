# thư viện chuẩn Python: queue - hàng đợi an toàn khi nhiều thread dùng chung
import queue

# thư viện chuẩn Python: threading - tạo thread và cờ dừng
import threading

# thư viện chuẩn Python: time - lấy thời gian
import time

# thư viện chuẩn Python: os - làm việc với file và đường dẫn
import os

# thư viện chuẩn Python: json - đổi dict thành chuỗi để ghi file
import json

# thư viện chuẩn Python: typing - TextIO (kiểu của file chữ đang mở)
from typing import TextIO

# từ file: config.py - số phần chia, thư mục pending, cỡ lô
from config import NUMBER_OF_PART, PENDING_FOLDER, BATCH_SIZE

# từ file: dto/interaction_log_dto.py - cấu trúc 1 log (hành động, phiên gợi ý)
from dto.interaction_log_dto import ActionLog, ShowLog

# ====== Hằng số chỉ dùng trong file này ======
QUEUE_MAX_SIZE = 10000  # đầy thì API trả lỗi 503, tránh tràn RAM
FLUSH_SECONDS = 2  # hoặc sau 2 giây (nếu có log chờ) thì ghi file

# Hàng đợi nằm trên RAM (hàm thư viện queue: tạo hàng đợi có giới hạn)
log_queue: queue.Queue[ActionLog | ShowLog] = queue.Queue(maxsize=QUEUE_MAX_SIZE)


def add_log_to_queue(log_data: ActionLog | ShowLog) -> bool:
    # Bỏ 1 log vào hàng đợi RAM.
    # Trả về True nếu bỏ vào được, False nếu hàng đợi đầy
    try:
        # hàm thư viện queue: bỏ log vào hàng đợi, đầy thì báo lỗi ngay, không chờ
        log_queue.put_nowait(log_data)
    except queue.Full:
        return False
    return True


# Cờ báo cho thread ghi file biết là cần dừng (hàm thư viện threading: tạo cờ)
stop_event = threading.Event()


def save_batch_to_files(batch_list: list[ActionLog | ShowLog]) -> None:
    # Nhận 1 lô log, chia theo user_id thành NUMBER_OF_PART phần, mỗi phần ghi 1 file.
    # Mỗi dòng trong file là 1 log dạng JSON (cấu trúc ở dto/interaction_log_dto.py)

    # --- Bước 1: tạo sẵn các danh sách rỗng, mỗi danh sách là phần việc của 1 thread ---
    part_list: list[list[ActionLog | ShowLog]] = []  # phần việc của từng thread
    part_number: int
    for part_number in range(NUMBER_OF_PART):
        part_list.append([])

    # --- Bước 2: chia log vào từng phần theo số dư của user_id ---
    # Ví dụ NUMBER_OF_PART = 4: user_id 5 chia 4 dư 1 nên vào phần 1
    # Cùng 1 user luôn vào cùng 1 phần, nên luôn do cùng 1 thread xử lý
    log_data: ActionLog | ShowLog
    for log_data in batch_list:
        part_number = log_data["user_id"] % NUMBER_OF_PART
        part_list[part_number].append(log_data)

    # --- Bước 3: ghi file cho từng phần ---
    # Giai đoạn 1: lọc ra các phần có log (phần rỗng thì không cần ghi file)
    part_number_has_log: list[int] = []
    for part_number in range(NUMBER_OF_PART):
        if len(part_list[part_number]) > 0:
            part_number_has_log.append(part_number)

    # Giai đoạn 2: ghi file cho các phần đã lọc
    file_id: str = str(time.time_ns())
    for part_number in part_number_has_log:
        part_folder: str = os.path.join(PENDING_FOLDER, "part_" + str(part_number))
        temp_path: str = os.path.join(part_folder, "batch_" + file_id + ".tmp")
        final_path: str = os.path.join(part_folder, "batch_" + file_id + ".batch")

        # Ghi vào file .tmp trước để worker không đọc nhầm file đang ghi dở
        batch_file: TextIO
        with open(temp_path, "w", encoding="utf-8") as batch_file:
            for log_data in part_list[part_number]:
                # hàm thư viện json: đổi dict thành 1 dòng chữ
                line_text: str = json.dumps(log_data, ensure_ascii=False)
                batch_file.write(line_text + "\n")

        # Ghi xong mới đổi tên thành .batch, lúc này worker mới thấy file
        # hàm thư viện os: đổi tên file
        os.replace(temp_path, final_path)


def writer_loop() -> None:
    # Việc của thread ghi file: lấy log từ hàng đợi, gom thành lô, ghi file
    batch_list: list[ActionLog | ShowLog] = []
    last_flush_time: float = time.time()

    while stop_event.is_set() == False:
        # --- Lấy 1 log từ hàng đợi (chờ tối đa 0.5 giây) ---
        try:
            # hàm thư viện queue: lấy 1 log ra khỏi hàng đợi
            log_data: ActionLog | ShowLog = log_queue.get(timeout=0.5)
            batch_list.append(log_data)
        except queue.Empty:
            pass

        # --- Kiểm tra có nên ghi file chưa ---
        should_save: bool = False

        # Trường hợp 1: đã gom đủ BATCH_SIZE log
        if len(batch_list) >= BATCH_SIZE:
            should_save = True

        # Trường hợp 2: đã chờ quá FLUSH_SECONDS giây và đang có log chờ ghi
        wait_time: float = time.time() - last_flush_time
        if wait_time >= FLUSH_SECONDS:
            if len(batch_list) > 0:
                should_save = True

        if should_save == True:
            save_batch_to_files(batch_list)
            batch_list = []
            last_flush_time = time.time()

    # --- Đã nhận lệnh dừng: lấy nốt log còn trong hàng đợi rồi ghi lần cuối ---
    while log_queue.empty() == False:
        # hàm thư viện queue: lấy 1 log ra ngay, không chờ
        log_data = log_queue.get_nowait()
        batch_list.append(log_data)

    if len(batch_list) > 0:
        save_batch_to_files(batch_list)
