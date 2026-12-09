# Chạy: python run_e2e_test.py   (trong thư mục e2e_test, PostgreSQL phải đang chạy)
#
# Bài test so sánh 3 cách ghi log user với CÙNG 1 chuỗi request, tăng dần số request mỗi giây:
#   - Cách cũ         : old_db_server.py, mỗi log mở kết nối mới, INSERT + COMMIT vào PostgreSQL
#   - Cách cũ có pool : old_db_pool_server.py, dùng lại kết nối nhưng vẫn INSERT + COMMIT từng log
#   - Cách mới        : ai_service/main.py (hàng đợi RAM -> file lô)
#                       + ai_service/workers/interaction_score_worker.py (tính điểm, ghi điểm vào PostgreSQL theo lô)
# Kết quả (số liệu, biểu đồ, báo cáo) nằm trong results/<thời gian chạy>/

# thư viện: psycopg2 - tạo database và bảng test, đếm số dòng
import psycopg2

# thư viện: requests - hỏi server đã chạy chưa, hàng đợi còn bao nhiêu log
import requests

# thư viện chuẩn Python: subprocess - bật server và worker thành process riêng
import subprocess

# thư viện chuẩn Python: sys - lấy đường dẫn python đang chạy, thêm đường dẫn import
import sys

# thư viện chuẩn Python: os - thư mục, file, biến môi trường
import os

# thư viện chuẩn Python: shutil - xóa cả thư mục
import shutil

# thư viện chuẩn Python: time - đo thời gian, ngủ
import time

# thư viện chuẩn Python: csv - ghi từng request ra file CSV
import csv

# thư viện chuẩn Python: datetime - đặt tên thư mục kết quả theo thời gian chạy
import datetime

# từ file: test_config.py - mọi con số cấu hình của bài test
from test_config import (
    TEST_FOLDER,
    AI_SERVICE_FOLDER,
    RUN_DATA_FOLDER,
    RESULT_FOLDER,
    SERVER_HOST,
    OLD_SERVER_PORT,
    STREAM_SERVER_PORT,
    OLD_POOL_SERVER_PORT,
    DB_POOL_SIZE,
    MAX_OPEN_CONNECTIONS,
    TEST_DB_NAME,
    REQUEST_PER_SECOND_LEVEL_LIST,
    SECONDS_PER_LEVEL,
    PAUSE_BETWEEN_LEVEL_SECONDS,
    WARM_UP_REQUEST_COUNT,
    RANDOM_SEED,
    WORKER_FINISH_TIMEOUT_SECONDS,
    REQUEST_TIMEOUT_SECONDS,
    NUMBER_OF_TEST_USER,
    get_db_config,
)

sys.path.insert(0, os.path.dirname(TEST_FOLDER))
# từ file: e2e_test/jwt_test_helper.py - tạo khóa bí mật và JWT giả lập cho user test
from jwt_test_helper import make_test_secret, make_test_token

# Server cách mới bắt đăng nhập (JWT) như thật. Khóa và key riêng cho lần chạy này
TEST_JWT_SECRET = make_test_secret()
TEST_INTERNAL_KEY = "load-test-internal-key"

# từ file: load_generator.py - tạo danh sách request, bắn tải 1 mức, tạo bộ sinh số ngẫu nhiên
from load_generator import make_request_plan, run_one_level, make_random_generator

# từ file: resource_monitor.py - bật/tắt thread đo CPU, RAM, số kết nối DB
from resource_monitor import start_monitor, stop_monitor

# từ file: make_report.py - vẽ biểu đồ và viết báo cáo HTML
from make_report import create_report

# Thêm thư mục ai_service vào đường dẫn import để dùng lại đúng công thức điểm của dự án
sys.path.insert(0, AI_SERVICE_FOLDER)
# từ file: ai_service/services/interaction_score_service.py - điểm cho 1 lần xem
# (để tự tính điểm đúng rồi so với kết quả của worker)
from services.interaction_score_service import get_view_score


def prepare_test_database():
    # Tạo database eventhub_e2e_test (nếu chưa có) và tạo lại bảng log kiểu cũ
    # (giống bảng user_event_interactions cũ)
    # hàm thư viện psycopg2: kết nối DB "postgres" để tạo database mới
    admin_connection = psycopg2.connect(**get_db_config("postgres"))
    admin_connection.autocommit = True
    with admin_connection.cursor() as cursor:
        cursor.execute("SELECT 1 FROM pg_database WHERE datname = %s", (TEST_DB_NAME,))
        if cursor.fetchone() is None:
            cursor.execute("CREATE DATABASE " + TEST_DB_NAME)
    admin_connection.close()

    sql = """
    DROP TABLE IF EXISTS user_event_interactions_old;
    CREATE TABLE user_event_interactions_old (
        id SERIAL PRIMARY KEY,
        users_id INTEGER NOT NULL,
        events_id INTEGER NOT NULL,
        interaction_type VARCHAR(255),
        dwell_seconds INTEGER NOT NULL DEFAULT 0,
        rec_session_id VARCHAR(64),
        created_at TIMESTAMP(6) NOT NULL DEFAULT CURRENT_TIMESTAMP
    );
    CREATE INDEX idx_old_users_id ON user_event_interactions_old (users_id);
    CREATE INDEX idx_old_events_id ON user_event_interactions_old (events_id);
    CREATE INDEX idx_old_timeline ON user_event_interactions_old (users_id, created_at);
    """
    test_connection = psycopg2.connect(**get_db_config(TEST_DB_NAME))
    with test_connection.cursor() as cursor:
        cursor.execute(sql)
    test_connection.commit()
    test_connection.close()


def count_old_table_rows():
    # Đếm số log cách cũ đã thật sự lưu được vào DB
    connection = psycopg2.connect(**get_db_config(TEST_DB_NAME))
    with connection.cursor() as cursor:
        cursor.execute("SELECT COUNT(*) FROM user_event_interactions_old")
        row = cursor.fetchone()
    connection.close()
    return row[0]


def reset_score_tables():
    # Xóa bảng điểm của lần chạy trước trong DB test (worker tự tạo lại lúc bật)
    connection = psycopg2.connect(**get_db_config(TEST_DB_NAME))
    with connection.cursor() as cursor:
        cursor.execute("DROP TABLE IF EXISTS user_event_scores, user_score_states")
    connection.commit()
    connection.close()


def read_worker_score_by_user():
    # Tổng điểm worker đã ghi vào DB của từng user: dict user_id -> tổng điểm
    connection = psycopg2.connect(**get_db_config(TEST_DB_NAME))
    with connection.cursor() as cursor:
        cursor.execute("SELECT user_id, SUM(score_value) FROM user_event_scores GROUP BY user_id")
        row_list = cursor.fetchall()
    connection.close()

    score_by_user = {}
    for row in row_list:
        score_by_user[row[0]] = row[1]
    return score_by_user


def start_process(command_list, working_folder, log_file_path):
    # Bật 1 process (server hoặc worker), ghi output ra file log
    environment = dict(os.environ)
    environment["LOG_DATA_FOLDER"] = RUN_DATA_FOLDER
    # để print tiếng Việt ra file không bị lỗi trên Windows
    environment["PYTHONIOENCODING"] = "utf-8"
    # Bài test này chỉ đo phần ghi log, nên tắt phần vector sự kiện
    # (nạp model embedding tốn CPU và RAM lúc khởi động)
    environment["EMBEDDING_ENABLED"] = "0"
    # Tắt phần in từng log của worker (in hàng nghìn dòng mỗi giây làm worker chậm, sai kết quả đo)
    environment["LOG_PRINT_ENABLED"] = "0"
    # Khóa kiểm tra JWT và key nội bộ cho server cách mới (server cách cũ không dùng)
    environment["JWT_SECRET"] = TEST_JWT_SECRET
    environment["INTERNAL_API_KEY"] = TEST_INTERNAL_KEY
    # Cách mới ghi điểm vào DB test, không đụng eventhub_db (server cách cũ không dùng biến này)
    environment["DB_NAME"] = TEST_DB_NAME

    log_file = open(log_file_path, "w", encoding="utf-8")
    # hàm thư viện subprocess: chạy lệnh thành process riêng
    one_process = subprocess.Popen(
        command_list, cwd=working_folder, env=environment, stdout=log_file, stderr=subprocess.STDOUT
    )
    return one_process, log_file


def wait_until_server_ready(port):
    # Hỏi server liên tục tới khi nó trả lời (tối đa 60 giây)
    url = "http://" + SERVER_HOST + ":" + str(port) + "/queue-size"
    for try_number in range(120):
        try:
            # hàm thư viện requests: gửi GET
            requests.get(url, timeout=1)
            return
        except requests.RequestException:
            time.sleep(0.5)
    raise RuntimeError(
        "Server ở cổng " + str(port) + " không chạy được, xem file log trong thư mục kết quả"
    )


def stop_process(one_process, log_file):
    # Tắt process và đóng file log
    # hàm thư viện subprocess: yêu cầu process dừng
    one_process.terminate()
    try:
        # hàm thư viện subprocess: chờ process dừng hẳn
        one_process.wait(timeout=10)
    except subprocess.TimeoutExpired:
        one_process.kill()
    log_file.close()


def make_all_plans():
    # Tạo sẵn request cho phần khởi động và cho từng mức tải. Cả 2 cách dùng chung đúng bộ này.
    random_generator = make_random_generator(RANDOM_SEED)
    warm_up_plan = make_request_plan(WARM_UP_REQUEST_COUNT, 1, random_generator)

    level_plan_list = []
    for request_per_second in REQUEST_PER_SECOND_LEVEL_LIST:
        payload_list = make_request_plan(request_per_second, SECONDS_PER_LEVEL, random_generator)
        level_plan_list.append(
            {"request_per_second": request_per_second, "payload_list": payload_list}
        )
    return warm_up_plan, level_plan_list


def get_percentile(sorted_value_list, percent):
    # Lấy giá trị ở vị trí percent% của list đã sắp xếp (ví dụ percent = 95 là p95)
    if len(sorted_value_list) == 0:
        return 0.0
    position = int(round(percent / 100 * (len(sorted_value_list) - 1)))
    return sorted_value_list[position]


def summarize_level(result_list, request_per_second):
    # Tóm tắt 1 mức tải: bao nhiêu request thành công, timeout, lỗi, thời gian trả lời p50/p95/p99
    ok_count = 0
    timeout_count = 0
    error_count = 0
    latency_list = []
    client_lag_list = []
    for result in result_list:
        latency_list.append(result["latency_seconds"] * 1000)
        client_lag_list.append(result["client_lag_seconds"] * 1000)
        if result["status"] == "OK":
            ok_count = ok_count + 1
        elif result["status"] == "TIMEOUT":
            timeout_count = timeout_count + 1
        else:
            error_count = error_count + 1

    latency_list.sort()
    client_lag_list.sort()
    sent_count = len(result_list)
    return {
        "request_per_second": request_per_second,
        "sent_count": sent_count,
        "ok_count": ok_count,
        "timeout_count": timeout_count,
        "error_count": error_count,
        "success_percent": round(ok_count * 100 / sent_count, 2),
        "ok_per_second": round(ok_count / SECONDS_PER_LEVEL, 1),
        "latency_p50_ms": round(get_percentile(latency_list, 50), 1),
        "latency_p95_ms": round(get_percentile(latency_list, 95), 1),
        "latency_p99_ms": round(get_percentile(latency_list, 99), 1),
        "latency_max_ms": round(latency_list[-1], 1),
        "client_lag_p95_ms": round(get_percentile(client_lag_list, 95), 1),
    }


def make_token_by_user():
    # Mỗi user test 1 JWT (giống mỗi người dùng thật đang đăng nhập)
    token_by_user = {}
    for user_id in range(1, NUMBER_OF_TEST_USER + 1):
        token_by_user[user_id] = make_test_token(TEST_JWT_SECRET, user_id)
    return token_by_user


def run_levels(
    mode_name, port, warm_up_plan, level_plan_list, after_level_function, token_by_user=None
):
    # Bắn hết các mức tải vào 1 server.
    # after_level_function được gọi sau mỗi mức (để đếm dữ liệu đã lưu).
    # token_by_user: JWT của từng user (server cách mới), None với server cách cũ
    url = "http://" + SERVER_HOST + ":" + str(port) + "/log"

    print("[" + mode_name + "] khởi động với", len(warm_up_plan), "request")
    warm_up_result_list = run_one_level(url, warm_up_plan, WARM_UP_REQUEST_COUNT, token_by_user)
    time.sleep(PAUSE_BETWEEN_LEVEL_SECONDS)

    level_output_list = []
    for level_plan in level_plan_list:
        request_per_second = level_plan["request_per_second"]
        print(
            "[" + mode_name + "] bắn",
            request_per_second,
            "request/giây trong",
            SECONDS_PER_LEVEL,
            "giây ...",
        )

        level_start = time.time()
        result_list = run_one_level(
            url, level_plan["payload_list"], request_per_second, token_by_user
        )
        level_end = time.time()

        # Nghỉ để server làm nốt request còn dở, rồi đếm dữ liệu đã lưu
        time.sleep(PAUSE_BETWEEN_LEVEL_SECONDS)
        saved_count = after_level_function()

        summary = summarize_level(result_list, request_per_second)
        summary["saved_total_after_level"] = saved_count
        summary["level_start"] = level_start
        summary["level_end"] = level_end
        print(
            "    thành công",
            summary["success_percent"],
            "%  | timeout",
            summary["timeout_count"],
            "| p95",
            summary["latency_p95_ms"],
            "ms | p99",
            summary["latency_p99_ms"],
            "ms",
        )

        level_output_list.append({"summary": summary, "result_list": result_list})
    return warm_up_result_list, level_output_list


def run_db_mode(mode_name, server_module_name, port, warm_up_plan, level_plan_list, output_folder):
    # Cách cũ (2 kiểu: mở kết nối mới mỗi log, hoặc dùng pool): mỗi log INSERT + COMMIT vào DB
    prepare_test_database()
    server_process, server_log = start_process(
        [
            sys.executable,
            "-m",
            "uvicorn",
            server_module_name + ":app",
            "--host",
            SERVER_HOST,
            "--port",
            str(port),
            "--no-access-log",
            "--log-level",
            "warning",
        ],
        TEST_FOLDER,
        os.path.join(output_folder, server_module_name + ".log"),
    )
    wait_until_server_ready(port)

    monitor_thread, monitor_stop, sample_list = start_monitor([server_process.pid])
    monitor_start = time.time()
    warm_up_result_list, level_output_list = run_levels(
        mode_name, port, warm_up_plan, level_plan_list, count_old_table_rows
    )
    stop_monitor(monitor_thread, monitor_stop)
    stop_process(server_process, server_log)

    # Kiểm tra dữ liệu: số request được trả lời OK và số dòng thật sự có trong DB
    ok_total = count_ok(warm_up_result_list, level_output_list)
    saved_total = count_old_table_rows()
    check = {
        "ok_response_total": ok_total,
        "saved_in_db_total": saved_total,
        "note": "Số dòng trong DB có thể lớn hơn số request OK: request bị timeout ở phía "
        "client vẫn có thể được server ghi xong sau đó.",
    }
    return {
        "monitor_start": monitor_start,
        "levels": level_output_list,
        "samples": sample_list,
        "check": check,
    }


def count_ok(warm_up_result_list, level_output_list):
    # Đếm tổng số request được trả lời OK (cả phần khởi động)
    ok_total = 0
    all_result_list = list(warm_up_result_list)
    for level_output in level_output_list:
        all_result_list.extend(level_output["result_list"])
    for result in all_result_list:
        if result["status"] == "OK":
            ok_total = ok_total + 1
    return ok_total


def count_stream_logs_done():
    # Đếm số log cách mới đã được worker xử lý xong (số dòng trong các file lô ở thư mục done)
    done_folder = os.path.join(RUN_DATA_FOLDER, "done")
    if os.path.exists(done_folder) == False:
        return 0

    # --- Giai đoạn 1: lọc ra các file lô ---
    batch_path_list = []
    for part_name in os.listdir(done_folder):
        part_folder = os.path.join(done_folder, part_name)
        for file_name in os.listdir(part_folder):
            if file_name.endswith(".batch"):
                batch_path_list.append(os.path.join(part_folder, file_name))

    # --- Giai đoạn 2: đếm số dòng ---
    line_count = 0
    for batch_path in batch_path_list:
        with open(batch_path, "r", encoding="utf-8") as file:
            for line in file:
                if line.strip() != "":
                    line_count = line_count + 1
    return line_count


def wait_for_worker_finish():
    # Chờ hàng đợi RAM rỗng và thư mục pending không còn file lô. Trả về số giây đã chờ
    queue_url = "http://" + SERVER_HOST + ":" + str(STREAM_SERVER_PORT) + "/queue-size"
    pending_folder = os.path.join(RUN_DATA_FOLDER, "pending")
    start_time = time.time()

    while time.time() - start_time < WORKER_FINISH_TIMEOUT_SECONDS:
        internal_header = {"X-Internal-Key": TEST_INTERNAL_KEY}
        queue_size = requests.get(queue_url, headers=internal_header, timeout=5).json()["size"]

        pending_file_count = 0
        for part_name in os.listdir(pending_folder):
            pending_file_count = pending_file_count + len(
                os.listdir(os.path.join(pending_folder, part_name))
            )

        if queue_size == 0 and pending_file_count == 0:
            return time.time() - start_time
        time.sleep(0.5)
    return -1


def verify_stream_scores(warm_up_result_list, level_output_list):
    # Tự tính điểm đúng của từng user từ các request OK, rồi so với điểm worker đã ghi vào DB
    # (điểm chỉ giảm theo ngày nên trong vài phút test gần như không đổi, cho phép lệch 0.1%)

    # --- Bước 1: tự tính điểm đúng ---
    all_result_list = list(warm_up_result_list)
    for level_output in level_output_list:
        all_result_list.extend(level_output["result_list"])

    # Có chống F5: cùng 1 user xem cùng 1 sự kiện trong
    # VIEW_REPEAT_MINUTES phút chỉ tính lần xem điểm cao nhất.
    # Cả phần stream của bài test chạy chưa tới 30 phút,
    # nên điểm đúng = tổng (điểm xem cao nhất của mỗi sự kiện).
    best_view_score_by_pair = {}
    for result in all_result_list:
        if result["status"] == "OK":
            pair_key = str(result["user_id"]) + "_" + str(result["event_id"])
            view_score = get_view_score(result["view_seconds"])
            if view_score > best_view_score_by_pair.get(pair_key, 0.0):
                best_view_score_by_pair[pair_key] = view_score

    expected_score_by_user = {}
    for pair_key in best_view_score_by_pair:
        user_id = int(pair_key.split("_")[0])
        old_score = expected_score_by_user.get(user_id, 0.0)
        expected_score_by_user[user_id] = old_score + best_view_score_by_pair[pair_key]

    # --- Bước 2: đọc điểm worker đã ghi vào DB, so từng user ---
    worker_score_by_user = read_worker_score_by_user()
    wrong_user_list = []
    for user_id in expected_score_by_user:
        worker_score = worker_score_by_user.get(user_id, 0.0)

        expected_score = expected_score_by_user[user_id]
        if abs(worker_score - expected_score) > expected_score * 0.001 + 0.001:
            wrong_user_list.append(
                {"user_id": user_id, "expected": expected_score, "worker": worker_score}
            )

    return {
        "checked_user_count": len(expected_score_by_user),
        "wrong_user_count": len(wrong_user_list),
        "wrong_user_example": wrong_user_list[:5],
    }


def run_stream_mode(warm_up_plan, level_plan_list, output_folder):
    # Cách mới: hàng đợi RAM -> file lô -> worker tính điểm -> ghi điểm vào DB theo lô
    if os.path.exists(RUN_DATA_FOLDER):
        # hàm thư viện shutil: xóa dữ liệu của lần chạy trước
        shutil.rmtree(RUN_DATA_FOLDER)
    reset_score_tables()

    server_process, server_log = start_process(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "main:app",
            "--host",
            SERVER_HOST,
            "--port",
            str(STREAM_SERVER_PORT),
            "--no-access-log",
            "--log-level",
            "warning",
        ],
        AI_SERVICE_FOLDER,
        os.path.join(output_folder, "stream_server.log"),
    )
    wait_until_server_ready(STREAM_SERVER_PORT)
    worker_process, worker_log = start_process(
        [sys.executable, "-m", "workers.interaction_score_worker"],
        AI_SERVICE_FOLDER,
        os.path.join(output_folder, "stream_worker.log"),
    )

    monitor_thread, monitor_stop, sample_list = start_monitor(
        [server_process.pid, worker_process.pid]
    )
    monitor_start = time.time()
    warm_up_result_list, level_output_list = run_levels(
        "CÁCH MỚI - stream",
        STREAM_SERVER_PORT,
        warm_up_plan,
        level_plan_list,
        count_stream_logs_done,
        make_token_by_user(),
    )

    print("[CÁCH MỚI - stream] chờ worker tính xong điểm ...")
    finish_seconds = wait_for_worker_finish()
    stop_monitor(monitor_thread, monitor_stop)

    check = verify_stream_scores(warm_up_result_list, level_output_list)
    check["ok_response_total"] = count_ok(warm_up_result_list, level_output_list)
    check["processed_log_total"] = count_stream_logs_done()
    check["worker_finish_seconds_after_load"] = round(finish_seconds, 2)
    check["note"] = (
        "So điểm từng user chỉ chính xác tuyệt đối khi không có timeout: "
        "request bị timeout ở phía client vẫn có thể đã vào hàng đợi và được worker tính, "
        "khi đó điểm của worker sẽ lớn hơn điểm tự tính."
    )

    stop_process(worker_process, worker_log)
    stop_process(server_process, server_log)
    return {
        "monitor_start": monitor_start,
        "levels": level_output_list,
        "samples": sample_list,
        "check": check,
    }


def save_raw_csv(mode_name, mode_output, output_folder):
    # Ghi từng request ra CSV (để mở bằng Excel nếu cần xem chi tiết)
    file_path = os.path.join(output_folder, "requests_" + mode_name + ".csv")
    with open(file_path, "w", newline="", encoding="utf-8") as file:
        # hàm thư viện csv: tạo bộ ghi CSV
        writer = csv.writer(file)
        writer.writerow(
            [
                "request_per_second",
                "sent_at_seconds",
                "latency_ms",
                "client_lag_ms",
                "status",
                "user_id",
                "view_seconds",
            ]
        )
        for level_output in mode_output["levels"]:
            request_per_second = level_output["summary"]["request_per_second"]
            for result in level_output["result_list"]:
                writer.writerow(
                    [
                        request_per_second,
                        round(result["sent_at"], 4),
                        round(result["latency_seconds"] * 1000, 2),
                        round(result["client_lag_seconds"] * 1000, 2),
                        result["status"],
                        result["user_id"],
                        result["view_seconds"],
                    ]
                )


def save_sample_csv(mode_name, mode_output, output_folder):
    # Ghi số đo tài nguyên theo thời gian ra CSV (để tìm nguyên nhân khi có lúc server bị giật)
    file_path = os.path.join(output_folder, "resource_" + mode_name + ".csv")
    with open(file_path, "w", newline="", encoding="utf-8") as file:
        writer = csv.writer(file)
        writer.writerow(
            [
                "seconds",
                "server_cpu_percent",
                "server_ram_mb",
                "machine_cpu_percent",
                "db_connection_count",
            ]
        )
        for sample in mode_output["samples"]:
            writer.writerow(
                [
                    round(sample["time"], 2),
                    sample["server_cpu_percent"],
                    round(sample["server_ram_mb"], 1),
                    sample["machine_cpu_percent"],
                    sample["db_connection_count"],
                ]
            )


def main():
    # --- Bước 1: tạo thư mục kết quả và dữ liệu test ---
    # hàm thư viện datetime: lấy thời gian hiện tại để đặt tên thư mục
    run_name = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    output_folder = os.path.join(RESULT_FOLDER, run_name)
    os.makedirs(output_folder, exist_ok=True)
    warm_up_plan, level_plan_list = make_all_plans()

    # --- Bước 2: chạy 3 cách với cùng dữ liệu ---
    old_output = run_db_mode(
        "CÁCH CŨ - ghi DB, mỗi log 1 kết nối mới",
        "old_db_server",
        OLD_SERVER_PORT,
        warm_up_plan,
        level_plan_list,
        output_folder,
    )
    print()
    old_pool_output = run_db_mode(
        "CÁCH CŨ CÓ POOL - ghi DB, dùng lại kết nối",
        "old_db_pool_server",
        OLD_POOL_SERVER_PORT,
        warm_up_plan,
        level_plan_list,
        output_folder,
    )
    print()
    stream_output = run_stream_mode(warm_up_plan, level_plan_list, output_folder)

    # --- Bước 3: lưu số liệu, vẽ biểu đồ, viết báo cáo ---
    mode_list = [
        {
            "key": "old_db",
            "label": "Cách cũ: ghi DB, mỗi log 1 kết nối mới",
            "color": "#d1495b",
            "output": old_output,
        },
        {
            "key": "old_db_pool",
            "label": "Cách cũ có pool: ghi DB, dùng lại kết nối",
            "color": "#edae49",
            "output": old_pool_output,
        },
        {
            "key": "stream",
            "label": "Cách mới: stream (hàng đợi RAM + worker)",
            "color": "#2e86ab",
            "output": stream_output,
        },
    ]
    for mode in mode_list:
        save_raw_csv(mode["key"], mode["output"], output_folder)
        save_sample_csv(mode["key"], mode["output"], output_folder)

    setting = {
        "request_per_second_levels": REQUEST_PER_SECOND_LEVEL_LIST,
        "seconds_per_level": SECONDS_PER_LEVEL,
        "request_timeout_seconds": REQUEST_TIMEOUT_SECONDS,
        "max_open_connections": MAX_OPEN_CONNECTIONS,
        "db_pool_size": DB_POOL_SIZE,
        "machine_cpu_count": os.cpu_count(),
    }
    report_path = create_report(setting, mode_list, output_folder)
    print()
    print("Xong. Báo cáo:", report_path)


if __name__ == "__main__":
    main()
