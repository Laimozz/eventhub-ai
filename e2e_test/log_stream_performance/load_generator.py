# Máy bắn tải: gửi request POST /log đều đặn theo lịch (ví dụ 600 request mỗi giây),
# không chờ request trước trả lời, rồi ghi lại thời gian trả lời của từng request.

# thư viện: aiohttp - gửi rất nhiều request HTTP cùng lúc
import aiohttp

# thư viện chuẩn Python: asyncio - chạy nhiều việc cùng lúc trên 1 thread
import asyncio

# thư viện chuẩn Python: random - tạo dữ liệu giả
import random

# thư viện chuẩn Python: time - đồng hồ chính xác (perf_counter) để đo thời gian trả lời
import time

# từ file: test_config.py - số user, số sự kiện, thời gian chờ tối đa, số kết nối tối đa
from test_config import (
    NUMBER_OF_TEST_USER,
    NUMBER_OF_TEST_EVENT,
    REQUEST_TIMEOUT_SECONDS,
    MAX_OPEN_CONNECTIONS,
)


def make_request_plan(request_per_second, seconds, random_generator):
    # Tạo sẵn danh sách log sẽ gửi ở 1 mức tải (cùng seed thì 2 cách nhận đúng cùng dữ liệu)
    total_request = request_per_second * seconds

    payload_list = []
    for request_index in range(total_request):
        # hàm thư viện random: lấy số nguyên ngẫu nhiên trong khoảng
        payload = {
            "user_id": random_generator.randint(1, NUMBER_OF_TEST_USER),
            "event_id": random_generator.randint(1, NUMBER_OF_TEST_EVENT),
            "action": "VIEW",
            "view_seconds": random_generator.randint(0, 180),
            "session_id": "",
        }
        payload_list.append(payload)
    return payload_list


def make_headers(payload, token_by_user):
    # Header gửi kèm request: có token_by_user thì gửi JWT của đúng user đó (giống frontend thật),
    # không có (server cách cũ) thì không gửi gì
    if token_by_user is None:
        return {}
    return {"Authorization": "Bearer " + token_by_user[payload["user_id"]]}


async def send_one_request(session, url, payload, scheduled_time, result_list, token_by_user):
    # Gửi 1 request và ghi lại kết quả.
    # Thời gian trả lời tính từ LÚC LẼ RA PHẢI GỬI (theo lịch),
    # nên nếu server chậm làm request phải xếp hàng
    # thì thời gian xếp hàng cũng được tính (đúng với cảm nhận của user thật).
    # Dùng time.perf_counter (chính xác tới micro giây). Không dùng đồng hồ của asyncio vì trên
    # Windows nó chỉ chính xác khoảng 15 ms
    # hàm thư viện time: lấy đồng hồ chính xác
    start_time = time.perf_counter()
    # máy bắn tải gửi trễ so với lịch bao lâu (để biết máy bắn tải có bị quá tải không)
    client_lag = start_time - scheduled_time

    status = "OK"
    try:
        # hàm thư viện aiohttp: đặt thời gian chờ tối đa cho cả request
        timeout = aiohttp.ClientTimeout(total=REQUEST_TIMEOUT_SECONDS)
        # hàm thư viện aiohttp: gửi POST dạng JSON
        headers = make_headers(payload, token_by_user)
        async with session.post(url, json=payload, headers=headers, timeout=timeout) as response:
            # hàm thư viện aiohttp: đọc hết nội dung trả về
            await response.read()
            if response.status != 200:
                status = "HTTP_" + str(response.status)
    except asyncio.TimeoutError:
        status = "TIMEOUT"
    except aiohttp.ClientError:
        status = "CONNECTION_ERROR"

    end_time = time.perf_counter()
    result_list.append(
        {
            "user_id": payload["user_id"],
            "event_id": payload["event_id"],
            "view_seconds": payload["view_seconds"],
            "sent_at": scheduled_time,
            "latency_seconds": end_time - scheduled_time,
            "client_lag_seconds": client_lag,
            "status": status,
        }
    )


async def run_one_level_async(url, payload_list, request_per_second, token_by_user):
    # Gửi hết payload_list với tốc độ request_per_second, chờ tất cả request xong.
    # token_by_user: {user_id: JWT} cho server cách mới (bắt đăng nhập), None cho server cách cũ
    result_list = []
    # hàm thư viện aiohttp: giới hạn số kết nối mở cùng lúc
    connector = aiohttp.TCPConnector(limit=MAX_OPEN_CONNECTIONS)

    async with aiohttp.ClientSession(connector=connector) as session:
        level_start_time = time.perf_counter()
        task_list = []

        for request_index in range(len(payload_list)):
            # Request thứ i phải gửi ở giây thứ i / request_per_second
            scheduled_time = level_start_time + request_index / request_per_second
            wait_seconds = scheduled_time - time.perf_counter()
            if wait_seconds > 0:
                # hàm thư viện asyncio: ngủ cho tới đúng lịch gửi
                await asyncio.sleep(wait_seconds)

            # hàm thư viện asyncio: cho request chạy nền, không chờ nó trả lời
            one_task = asyncio.create_task(
                send_one_request(
                    session,
                    url,
                    payload_list[request_index],
                    scheduled_time,
                    result_list,
                    token_by_user,
                )
            )
            task_list.append(one_task)

        # hàm thư viện asyncio: chờ mọi request xong (trả lời, lỗi, hoặc hết giờ)
        await asyncio.gather(*task_list)

    # Đổi thời gian gửi về dạng "giây thứ mấy của mức tải này" cho dễ vẽ biểu đồ
    for result in result_list:
        result["sent_at"] = result["sent_at"] - level_start_time
    return result_list


def run_one_level(url, payload_list, request_per_second, token_by_user=None):
    # Bản thường (không async) để file khác gọi cho dễ
    # hàm thư viện asyncio: chạy hàm async tới khi xong
    return asyncio.run(run_one_level_async(url, payload_list, request_per_second, token_by_user))


def make_random_generator(seed):
    # hàm thư viện random: tạo bộ sinh số ngẫu nhiên riêng, cùng seed thì ra cùng dãy số
    return random.Random(seed)
