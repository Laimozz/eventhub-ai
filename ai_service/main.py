# Điểm khởi động của AI service: tạo app, gắn các nhóm API (routers/),
# bật các thread chạy nền. Chạy (trong thư mục ai_service):
#   Cửa sổ 1: uvicorn main:app --port 8000
#   Cửa sổ 2: python -m workers.interaction_score_worker
#
# Cấu trúc thư mục (mỗi tầng chỉ gọi tầng ngay dưới nó):
#   routers/       controller: nhận request, kiểm tra đầu vào, gọi services
#   services/      nghiệp vụ: ghép các bước
#   repositories/  tầng SQL: chỉ chứa câu truy vấn PostgreSQL
#   ai/            phần AI: Gemini embedding, kho vector, gọi LLM, kiểm tra SQL của AI
#   workers/       chạy nền: hàng đợi log, worker tính điểm

# thư viện: fastapi - tạo app web
from fastapi import FastAPI

# thư viện chuẩn Python: contextlib - dùng cho lifespan (chạy code lúc bật/tắt app)
from contextlib import asynccontextmanager

# thư viện chuẩn Python: collections.abc - AsyncIterator (kiểu của hàm lifespan)
from collections.abc import AsyncIterator

# thư viện chuẩn Python: threading - tạo thread chạy nền
import threading

# từ file: config.py - hàm make_folders (tạo thư mục), bật/tắt embedding
from config import make_folders, EMBEDDING_ENABLED

# từ file: workers/interaction_log_queue.py - stop_event (cờ dừng), writer_loop (việc của thread ghi file)
from workers.interaction_log_queue import stop_event, writer_loop

# từ file: services/vector_sync_service.py - thread đọc hộp thư sửa sự kiện để cập nhật vector
from services.vector_sync_service import event_vector_loop

# từ file: routers/recommendation_router.py - API gợi ý, tìm kiếm, nhận log
from routers import recommendation_router

# từ file: routers/organizer_chat_router.py - API chatbot cho nhà tổ chức
from routers import organizer_chat_router

# từ file: routers/assistant_router.py - trợ lý hỏi đáp cho khách hàng, nhân viên, admin
from routers import assistant_router

# từ file: services/recommendation_service.py - tìm kiếm bằng chữ (dùng để chạy thử lúc bật app)
from services.recommendation_service import search_events


def warm_up_search() -> None:
    # Tìm thử 1 câu lúc bật app: tạo sẵn kết nối Gemini, vector sự kiện còn thiếu, bể kết nối DB.
    # Không có bước này thì người đầu tiên gõ tìm kiếm phải đợi khoảng 5 giây
    try:
        search_events(0, "sự kiện", 1)
        print("Tìm kiếm (Gemini embedding) đã sẵn sàng")
    except Exception as error:
        print(f"Chạy thử tìm kiếm lỗi: {error}")


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    # --- Chạy khi app bật: tạo thư mục và bật thread ghi file ---
    make_folders()
    stop_event.clear()

    # hàm thư viện threading: tạo thread, giao cho nó chạy hàm writer_loop
    writer_thread: threading.Thread = threading.Thread(target=writer_loop)
    # hàm thư viện threading: bắt đầu chạy thread
    writer_thread.start()

    # Bật thread tạo/cập nhật vector sự kiện (Gemini embedding cho sự kiện mới/vừa sửa)
    vector_stop_event: threading.Event = threading.Event()
    if EMBEDDING_ENABLED == True:
        # daemon=True: thread đang mã hóa dở thì tắt app vẫn tắt được
        # (lần sau tự làm lại vì log vẫn là PENDING)
        vector_thread: threading.Thread = threading.Thread(
            target=event_vector_loop, args=(vector_stop_event,), daemon=True
        )
        vector_thread.start()

        threading.Thread(
            target=warm_up_search,
            daemon=True,
        ).start()

    yield

    vector_stop_event.set()

    # --- Chạy khi app tắt: giương cờ dừng, đợi thread ghi nốt log còn lại ---
    stop_event.set()
    # hàm thư viện threading: đợi thread chạy xong
    writer_thread.join()


app = FastAPI(
    title="EventHub AI - Recommendation",
    lifespan=lifespan,
)
# hàm thư viện fastapi: gắn các nhóm API vào app
app.include_router(recommendation_router.router)
app.include_router(organizer_chat_router.router)
app.include_router(assistant_router.router)
