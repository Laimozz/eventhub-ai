import asyncio
from fastapi import FastAPI, Query
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
import numpy as np
import db
import engine

app = FastAPI(
    title="EventHub AI Recommendation & Evaluation Service",
    description="Dịch vụ gợi ý sự kiện bằng Vector Embedding và chấm điểm độ chính xác của AI",
    version="1.0.0"
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.on_event("startup")
async def start_auto_sync_background_worker():
    """Tự động kiểm tra outbox `event_ai_sync_logs` và `user_ai_sync_logs` định kỳ để nạp vector mới vào ChromaDB"""
    async def sync_loop():
        await asyncio.sleep(2)
        while True:
            try:
                # 1. Quét và đồng bộ sự kiện mới / cập nhật
                pending_events = db.fetch_pending_sync_events()
                if pending_events:
                    count_ev = engine.sync_events_to_vectordb(pending_events)
                    event_ids = [ev["event_id"] for ev in pending_events]
                    db.mark_sync_logs_processed(event_ids)
                    print(f"[AI AUTO-SYNC] Đã đồng bộ {count_ev} sự kiện từ Outbox vào VectorDB: {event_ids}")

                # 2. Quét và đồng bộ profile người dùng mới / cập nhật
                pending_users = db.fetch_pending_sync_users()
                if pending_users:
                    count_usr = engine.sync_users_to_vectordb(pending_users)
                    user_ids = [u["user_id"] for u in pending_users]
                    db.mark_user_sync_logs_processed(user_ids)
                    print(f"[AI AUTO-SYNC] Đã đồng bộ {count_usr} người dùng từ Outbox vào Profile VectorDB: {user_ids}")
            except Exception as e:
                print(f"[AI AUTO-SYNC WARN] Lỗi khi quét outbox: {e}")
            await asyncio.sleep(10)

    asyncio.create_task(sync_loop())


class InteractionRequest(BaseModel):
    user_id: int | None = None
    event_id: int
    action_type: str = "VIEW"     # 'VIEW', 'CLICK', 'SEARCH_CLICK'
    dwell_seconds: int = 0        # Số giây khách dừng lại xem sự kiện
    rec_log_id: int | None = None # Gắn kèm rec_log_id nếu bấm từ card gợi ý


class ImpressionFeedbackRequest(BaseModel):
    rec_log_id: int               # Mã phiên gợi ý nhận được lúc tải 6 card
    clicked_event_id: int         # ID sự kiện khách vừa bấm trong 6 card đó
    is_booked: bool = False       # Khách có đặt vé thành công từ card này không?


@app.post("/ai/sync-events")
def sync_pending_events():
    """
    Đọc các sự kiện mới thêm hoặc mới sửa trong hộp thư `event_ai_sync_logs` (status = 'PENDING'),
    chạy mô hình Embedding và lưu/cập nhật vào ChromaDB.
    """
    pending = db.fetch_pending_sync_events()
    if not pending:
        return {"status": "NO_CHANGES", "synced_count": 0, "message": "Không có sự kiện nào cần đồng bộ."}

    count = engine.sync_events_to_vectordb(pending)
    event_ids = [ev["event_id"] for ev in pending]
    db.mark_sync_logs_processed(event_ids)

    return {
        "status": "SUCCESS",
        "synced_count": count,
        "synced_event_ids": event_ids
    }


@app.post("/ai/sync-users")
def sync_pending_users():
    """
    Đọc các người dùng mới đăng ký hoặc cập nhật trong `user_ai_sync_logs` (status = 'PENDING'),
    tính Profile Anchor Vector và lưu/cập nhật vào ChromaDB.
    """
    pending = db.fetch_pending_sync_users()
    if not pending:
        return {"status": "NO_CHANGES", "synced_count": 0, "message": "Không có người dùng nào cần đồng bộ."}

    count = engine.sync_users_to_vectordb(pending)
    user_ids = [u["user_id"] for u in pending]
    db.mark_user_sync_logs_processed(user_ids)

    return {
        "status": "SUCCESS",
        "synced_count": count,
        "synced_user_ids": user_ids
    }


@app.post("/ai/rebuild-all")
def rebuild_all_event_vectors():
    """Quét toàn bộ sự kiện trong PostgreSQL và tạo lại toàn bộ Vector trong ChromaDB"""
    events = db.fetch_all_events_for_rebuild()
    count = engine.sync_events_to_vectordb(events)
    event_ids = [ev["event_id"] for ev in events]
    db.mark_sync_logs_processed(event_ids)
    return {
        "status": "SUCCESS",
        "total_events_embedded": count
    }


@app.post("/ai/interactions")
def log_user_interaction(req: InteractionRequest):
    """
    Ghi nhận hành vi của khách hàng (kèm số giây xem dwell_seconds) vào PostgreSQL.
    Nếu có rec_log_id (bấm từ card gợi ý), tự động cập nhật feedback chấm điểm cho card đó.
    """
    interaction_id = db.insert_interaction_log(
        user_id=req.user_id,
        event_id=req.event_id,
        action_type=req.action_type,
        dwell_seconds=req.dwell_seconds
    )
    if req.rec_log_id:
        db.update_impression_feedback(
            rec_log_id=req.rec_log_id,
            clicked_event_id=req.event_id,
            is_booked=False
        )
    return {
        "status": "RECORDED",
        "interaction_id": interaction_id
    }


@app.get("/ai/recommend/{user_id}")
def get_recommendations(user_id: int, top_k: int = Query(10, ge=1, le=50)):
    """
    Trả về Top card sự kiện gợi ý cho khách hàng trên trang chủ (mặc định Top 10 kèm phân trang):
    - Áp dụng Multi-Interest Max-Pooling + Session Recency Intent + City Location Boost.
    - Đa dạng hóa đề xuất (Diversity / Serendipity Quota) chống độc tôn vector cứng.
    - Tự động loại bỏ các sự kiện đã kết thúc.
    - Lưu lại toàn bộ ID gợi ý vào bảng `ai_recommendation_logs` để phục vụ chấm bài.
    """
    actual_user_id = user_id if user_id > 0 else None
    profile = db.fetch_user_profile(user_id) if actual_user_id else None
    user_logs = db.fetch_user_timeline(user_id) if actual_user_id else []
    candidate_events = db.fetch_available_candidate_events()
    user_city = profile.get("city") if profile else None

    recommendations, strategy = engine.rank_candidates_hybrid(
        user_id=actual_user_id,
        profile=profile,
        user_logs=user_logs,
        candidate_events=candidate_events,
        top_k=top_k
    )

    # Cold-start fallback nếu user mới tinh hoặc chưa đăng nhập hoặc server chưa tính kịp
    if not recommendations:
        strategy = "POPULAR_FALLBACK"
        pop_events = db.fetch_popular_active_events(top_k=top_k, user_city=user_city)
        recommendations = [
            {
                "event_id": row["event_id"],
                "title": row["title"],
                "category": row["category"],
                "city": row["city"],
                "similarity_score": None
            }
            for row in pop_events
        ]

    rec_ids = [item["event_id"] for item in recommendations]
    rec_log_id = db.save_recommendation_impression(user_id=actual_user_id, recommended_ids=rec_ids)

    # Lấy thông tin card hoàn chỉnh khớp 100% với PublicEventSummaryResponse của Frontend & Backend
    card_details = db.fetch_events_summary_by_ids(rec_ids)
    sim_lookup = {item["event_id"]: item.get("similarity_score") for item in recommendations}
    for card in card_details:
        card["similarityScore"] = sim_lookup.get(card["id"])
        card["recLogId"] = rec_log_id

    return {
        "rec_log_id": rec_log_id,
        "user_id": user_id,
        "strategy": strategy,
        "user_city": user_city,
        "history_interaction_count": len(user_logs),
        "recommended_event_ids": rec_ids,
        "cards": card_details
    }


@app.post("/ai/recommend/feedback")
def record_recommendation_click(req: ImpressionFeedbackRequest):
    """
    Khi khách hàng bấm vào 1 trong 6 card gợi ý trên giao diện, gọi API này kèm `rec_log_id`
    để hệ thống chấm điểm xem khách bấm vào card vị trí số mấy (1..6).
    """
    updated = db.update_impression_feedback(
        rec_log_id=req.rec_log_id,
        clicked_event_id=req.clicked_event_id,
        is_booked=req.is_booked
    )
    if not updated:
        return {
            "status": "IGNORED",
            "message": "Sự kiện được bấm không nằm trong 6 card của phiên gợi ý này."
        }
    return {
        "status": "SCORED",
        "rec_log_id": updated["id"],
        "hit_rank": updated["hit_rank"],
        "is_booked": updated["is_booked"]
    }


@app.get("/ai/evaluate/real-impressions")
def evaluate_real_impressions():
    """
    API Chấm bài Thực tế (Online Evaluation):
    Thống kê trực tiếp từ các phiên hiển thị 6 card trên Web xem AI đoán trúng bao nhiêu %,
    điểm vị trí MRR, NDCG và số lượt bấm ở từng vị trí Card #1 -> Card #6.
    """
    stat = db.fetch_real_impression_metrics()
    total = stat["total_sessions"]
    hits = stat["hit_sessions"]
    booked = stat["booked_sessions"]

    hit_rate = (hits / total) if total > 0 else 0.0
    conversion_rate = (booked / total) if total > 0 else 0.0

    return {
        "evaluation_mode": "REAL_WEB_IMPRESSIONS_TOP_6",
        "total_recommendation_sessions": total,
        "hit_sessions": hits,
        "booked_sessions": booked,
        "hit_rate_at_6": round(hit_rate, 4),
        "hit_rate_percent": f"{round(hit_rate * 100, 2)}%",
        "conversion_rate_percent": f"{round(conversion_rate * 100, 2)}%",
        "mrr_score": round(float(stat["mrr_score"]), 4),
        "ndcg_score": round(float(stat["ndcg_score"]), 4),
        "card_position_clicks": {
            "card_1": stat["card_1_clicks"],
            "card_2": stat["card_2_clicks"],
            "card_3": stat["card_3_clicks"],
            "card_4": stat["card_4_clicks"],
            "card_5": stat["card_5_clicks"],
            "card_6": stat["card_6_clicks"]
        }
    }


@app.get("/ai/evaluate/offline-simulation")
def evaluate_offline_simulation(top_k: int = Query(6, ge=1, le=20)):
    """
    API Chấm bài Giả lập trên lịch sử DB (Offline Leave-Last-Out Evaluation):
    Dùng N-1 hành động đầu để tính Vector và kiểm tra xem hành động thứ N có nằm trong Top K không.
    """
    user_ids = db.fetch_all_users_with_activity()
    all_logs = {uid: db.fetch_user_timeline(uid) for uid in user_ids}
    return engine.evaluate_offline_history(all_logs, top_k=top_k)


@app.get("/ai/admin/sync-queue")
def get_admin_sync_queue():
    """API cho trang Admin theo dõi hộp thư đồng bộ sự kiện"""
    return {"queue": db.fetch_sync_queue_status()}


@app.get("/ai/admin/vector-map")
def get_admin_vector_map():
    """API trả về tọa độ 2D (PCA) của các Sự kiện và Người dùng để vẽ biểu đồ trên Web Admin"""
    user_ids = db.fetch_all_users_with_activity()
    user_logs = {uid: db.fetch_user_timeline(uid) for uid in user_ids}
    return engine.export_2d_vector_map(user_logs_dict=user_logs)


class UserInterestsRequest(BaseModel):
    interests: str


@app.get("/ai/users/{user_id}/embedding")
def get_user_embedding(user_id: int):
    """
    API kiểm tra và trích xuất Vector Embedding của User:
    - Tính toán động từ lịch sử tương tác (VIEW + dwell_seconds, CLICK, SEARCH_CLICK, BOOK).
    - Trả về độ lớn L2, 10 giá trị đầu của vector 384 chiều, danh sách các sự kiện đóng góp trọng số.
    """
    user_logs = db.fetch_user_timeline(user_id) if user_id > 0 else []
    if not user_logs:
        return {
            "user_id": user_id,
            "has_embedding": False,
            "status": "COLD_START",
            "message": "Người dùng chưa có lịch sử tương tác. Hệ thống dùng chiến lược Cold Start (Sự kiện thịnh hành).",
            "dimension": 384,
            "interaction_count": 0
        }

    user_vec, contributions, count = engine.get_user_embedding_summary(user_logs)
    if user_vec is None:
        return {
            "user_id": user_id,
            "has_embedding": False,
            "status": "EVENTS_NOT_INDEXED",
            "message": "Các sự kiện người dùng tương tác chưa có trong ChromaDB (cần chạy đồng bộ).",
            "dimension": 384,
            "interaction_count": len(user_logs)
        }

    return {
        "user_id": user_id,
        "has_embedding": True,
        "status": "PERSONALIZED_EMBEDDING",
        "dimension": len(user_vec),
        "interaction_count": len(user_logs),
        "vector_l2_norm": round(float(np.linalg.norm(user_vec)), 4),
        "vector_sample_10": [round(float(x), 5) for x in user_vec[:10]],
        "contributing_interactions": contributions
    }


@app.post("/ai/users/{user_id}/embedding-from-interests")
def compute_embedding_from_interests(user_id: int, req: UserInterestsRequest):
    """
    Tạo Vector Embedding trực tiếp từ mô tả sở thích (cho người dùng mới đăng ký):
    Ví dụ: 'Thích đại nhạc hội EDM, liveshow rock, hội thảo AI & Khởi nghiệp'
    """
    vec = engine.embed_user_from_interests(req.interests)
    if vec is None:
        return {"user_id": user_id, "has_embedding": False, "error": "Chuỗi sở thích trống."}

    candidate_ids = db.fetch_available_candidate_ids()
    candidates = engine.event_collection.get(ids=candidate_ids, include=["embeddings", "metadatas"])
    top_matches = []
    if candidates["ids"]:
        for eid, emb, meta in zip(candidates["ids"], candidates["embeddings"], candidates["metadatas"]):
            ev_vec = np.array(emb, dtype=np.float32)
            similarity = float(np.dot(vec, ev_vec))
            top_matches.append({
                "event_id": int(eid),
                "title": meta["title"],
                "category": meta["category"],
                "similarity": round(similarity, 4)
            })
        top_matches.sort(key=lambda x: x["similarity"], reverse=True)

    return {
        "user_id": user_id,
        "interests": req.interests,
        "has_embedding": True,
        "dimension": len(vec),
        "vector_sample_10": [round(float(x), 5) for x in vec[:10]],
        "top_matching_events": top_matches[:6]
    }
