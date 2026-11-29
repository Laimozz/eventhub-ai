# Bộ đo tài nguyên: cứ MONITOR_INTERVAL_SECONDS giây đo 1 lần
#   - CPU và RAM của các process server (server API, worker)
#   - CPU của cả máy
#   - Số kết nối đang mở tới database test (PostgreSQL)

# thư viện: psutil - đo CPU, RAM của process và của máy
import psutil

# thư viện: psycopg2 - hỏi PostgreSQL đang có bao nhiêu kết nối
import psycopg2

# thư viện chuẩn Python: threading - chạy việc đo ở thread riêng
import threading

# thư viện chuẩn Python: time - lấy thời gian, ngủ giữa 2 lần đo
import time

# từ file: test_config.py - thời gian giữa 2 lần đo, tên database test, hàm lấy thông tin kết nối
from test_config import MONITOR_INTERVAL_SECONDS, TEST_DB_NAME, get_db_config


def count_db_connections(admin_connection):
    # Đếm số kết nối đang mở tới database test
    sql = "SELECT COUNT(*) FROM pg_stat_activity WHERE datname = %s"
    try:
        with admin_connection.cursor() as cursor:
            # hàm thư viện psycopg2: chạy câu đếm
            cursor.execute(sql, (TEST_DB_NAME,))
            row = cursor.fetchone()
        return row[0]
    except psycopg2.Error:
        return -1


def monitor_loop(process_id_list, sample_list, stop_event):
    # Việc của thread đo: đo liên tục tới khi stop_event được bật

    # --- Bước 1: chuẩn bị process cần đo ---
    process_list = []
    for process_id in process_id_list:
        # hàm thư viện psutil: lấy process theo id
        one_process = psutil.Process(process_id)
        # Lần gọi cpu_percent đầu tiên luôn ra 0, gọi trước để lần sau ra số đúng
        one_process.cpu_percent()
        process_list.append(one_process)
    # hàm thư viện psutil: gọi trước để lần sau ra số đúng
    psutil.cpu_percent()

    # Dùng kết nối tới DB "postgres"
    # (không phải DB test) để không tính chính nó vào số kết nối DB test
    # hàm thư viện psycopg2: mở kết nối, autocommit để mỗi câu đếm thấy số mới nhất
    admin_connection = psycopg2.connect(**get_db_config("postgres"))
    admin_connection.autocommit = True
    start_time = time.time()

    # --- Bước 2: đo lặp lại ---
    while stop_event.is_set() == False:
        # hàm thư viện threading: chờ 1 khoảng hoặc dừng ngay nếu có lệnh dừng
        stop_event.wait(MONITOR_INTERVAL_SECONDS)

        server_cpu_percent = 0.0
        server_ram_mb = 0.0
        for one_process in process_list:
            try:
                # hàm thư viện psutil: % CPU của process từ lần đo trước
                # (100% = 1 nhân CPU chạy hết sức)
                server_cpu_percent = server_cpu_percent + one_process.cpu_percent()
                # hàm thư viện psutil: RAM process đang dùng (byte)
                server_ram_mb = server_ram_mb + one_process.memory_info().rss / 1024 / 1024
            except psutil.Error:
                pass

        sample_list.append(
            {
                "time": time.time() - start_time,
                "server_cpu_percent": server_cpu_percent,
                "server_ram_mb": server_ram_mb,
                # hàm thư viện psutil: % CPU của cả máy (100% = mọi nhân chạy hết sức)
                "machine_cpu_percent": psutil.cpu_percent(),
                "db_connection_count": count_db_connections(admin_connection),
            }
        )

    admin_connection.close()


def start_monitor(process_id_list):
    # Bật thread đo. Trả về (thread, cờ dừng, list kết quả đo)
    sample_list = []
    # hàm thư viện threading: tạo cờ dừng
    stop_event = threading.Event()
    # hàm thư viện threading: tạo thread chạy monitor_loop
    monitor_thread = threading.Thread(
        target=monitor_loop, args=(process_id_list, sample_list, stop_event), daemon=True
    )
    # hàm thư viện threading: bắt đầu chạy thread
    monitor_thread.start()
    return monitor_thread, stop_event, sample_list


def stop_monitor(monitor_thread, stop_event):
    # Dừng thread đo và chờ nó kết thúc
    stop_event.set()
    # hàm thư viện threading: đợi thread chạy xong
    monitor_thread.join()
