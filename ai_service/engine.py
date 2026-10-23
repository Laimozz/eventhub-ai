import math
from collections import Counter
from datetime import datetime
import numpy as np
import chromadb
from sentence_transformers import SentenceTransformer
from sklearn.decomposition import PCA
from config import (
    CHROMA_PATH,
    EMBEDDING_MODEL_NAME,
    ACTION_WEIGHTS,
    TIME_DECAY_LAMBDA,
    ENDED_EVENT_PENALTY,
    MAX_DWELL_BONUS
)

# 1. Nạp mô hình Pre-trained Embedding
embedding_model = SentenceTransformer(EMBEDDING_MODEL_NAME)

# 2. Khởi tạo ChromaDB lưu trữ cục bộ tại thư mục ./chroma_data
chroma_client = chromadb.PersistentClient(path=CHROMA_PATH)
event_collection = chroma_client.get_or_create_collection(
    name="eventhub_events",
    metadata={"hnsw:space": "cosine"}
)
user_profile_collection = chroma_client.get_or_create_collection(
    name="eventhub_user_profiles",
    metadata={"hnsw:space": "cosine"}
)


def format_event_text(ev):
    """
    Ghép các trường thông tin quan trọng của sự kiện thành văn bản ngữ nghĩa:
    Tên sự kiện + Thể loại + Nhà tổ chức + Khách mời + Địa điểm + Mô tả.
    """
    return (
        f"Tên sự kiện: {ev['title']}. "
        f"Thể loại: {ev['category_name']}. "
        f"Nhà tổ chức: {ev['organizer_name']}. "
        f"Khách mời và nghệ sĩ: {ev['guests']}. "
        f"Địa điểm: {ev['city']}, {ev['address']}. "
        f"Nội dung chi tiết: {ev['description'] or ''}"
    )


def sync_events_to_vectordb(events):
    """
    Chạy mô hình Embedding cho danh sách sự kiện và lưu (upsert) vào ChromaDB.
    Nếu sự kiện đã tồn tại (do sửa lần 2, lần 3), hàm upsert sẽ tự động ghi đè vector mới nhất.
    """
    if not events:
        return 0

    ids = [str(ev["event_id"]) for ev in events]
    texts = [format_event_text(ev) for ev in events]
    metadatas = [
        {
            "title": ev["title"],
            "category": ev["category_name"],
            "organizer": ev["organizer_name"],
            "city": ev["city"],
            "status": ev["status"]
        }
        for ev in events
    ]

    # Sinh vector đã chuẩn hóa L2 (độ dài vector = 1.0)
    vectors = embedding_model.encode(texts, normalize_embeddings=True).tolist()

    event_collection.upsert(
        ids=ids,
        embeddings=vectors,
        metadatas=metadatas,
        documents=texts
    )
    return len(ids)


def format_user_profile_text(profile):
    """
    Ghép thông tin nhân khẩu học của User thành văn bản ngữ nghĩa để tạo Vector Mỏ Neo:
    Giới tính + Độ tuổi + Nơi sống + Thể loại sự kiện yêu thích.
    """
    age_str = ""
    if profile.get("date_of_birth"):
        try:
            birth_year = profile["date_of_birth"].year
            current_year = datetime.utcnow().year
            age = current_year - birth_year
            age_str = f"{age} tuổi"
        except Exception:
            pass
    gender_str = profile.get("gender") or "khách hàng"
    city_str = profile.get("city") or "toàn quốc"
    categories_str = profile.get("preferred_categories") or "tất cả thể loại âm nhạc, công nghệ, thể thao"
    return (
        f"Khách hàng {gender_str} {age_str}, sinh sống và làm việc tại {city_str}. "
        f"Sở thích và thể loại sự kiện quan tâm: {categories_str}."
    )


def sync_users_to_vectordb(users):
    """
    Chạy mô hình Embedding cho danh sách Profile User và lưu (upsert) vào ChromaDB.
    """
    if not users:
        return 0

    ids = [str(u["user_id"]) for u in users]
    texts = [format_user_profile_text(u) for u in users]
    metadatas = [
        {
            "full_name": u.get("full_name") or "",
            "city": u.get("city") or "",
            "gender": u.get("gender") or "",
            "categories": u.get("preferred_categories") or ""
        }
        for u in users
    ]

    vectors = embedding_model.encode(texts, normalize_embeddings=True).tolist()
    user_profile_collection.upsert(
        ids=ids,
        embeddings=vectors,
        metadatas=metadatas,
        documents=texts
    )
    return len(ids)


def calculate_single_interaction_weight(action_type, dwell_seconds, action_time, event_end_time, ref_time):
    """
    Tính trọng số tổng hợp của 1 hành vi khách hàng:
    Total_Weight = w_action * d_time * p_ended
    """
    action = (action_type or "VIEW").upper()
    w_action = ACTION_WEIGHTS.get(action, 0.1)

    # Cộng điểm thưởng nếu khách dừng lại đọc sự kiện lâu (tối đa 60 giây)
    if action == "VIEW" and dwell_seconds > 0:
        dwell_bonus = min(MAX_DWELL_BONUS, (dwell_seconds / 60.0) * MAX_DWELL_BONUS)
        w_action += dwell_bonus

    # Suy biến theo thời gian tương tác: tương tác càng lâu thì sức kéo càng giảm
    days_elapsed = max(0.0, (ref_time - action_time).total_seconds() / 86400.0)
    d_time = math.exp(-TIME_DECAY_LAMBDA * days_elapsed)

    # Suy biến nếu sự kiện đó hiện đã kết thúc
    p_ended = ENDED_EVENT_PENALTY if (event_end_time and event_end_time < ref_time) else 1.0

    return w_action * d_time * p_ended


def build_user_vector(user_logs, ref_time=None):
    """
    Tổng hợp User Vector từ chuỗi lịch sử hành vi của khách hàng
    và chuẩn hóa L2 để nằm trên mặt cầu đơn vị.
    """
    if not user_logs:
        return None

    if ref_time is None:
        ref_time = datetime.utcnow()

    interacted_ids = list({str(log["event_id"]) for log in user_logs})
    stored = event_collection.get(ids=interacted_ids, include=["embeddings"])

    if not stored["ids"]:
        return None

    vec_lookup = {
        eid: np.array(emb, dtype=np.float32)
        for eid, emb in zip(stored["ids"], stored["embeddings"])
    }

    user_vec = None

    for log in user_logs:
        eid = str(log["event_id"])
        if eid not in vec_lookup:
            continue

        weight = calculate_single_interaction_weight(
            action_type=log["action_type"],
            dwell_seconds=log.get("dwell_seconds", 0),
            action_time=log["action_time"],
            event_end_time=log.get("event_end_time"),
            ref_time=ref_time
        )

        pull_vec = weight * vec_lookup[eid]
        user_vec = pull_vec if user_vec is None else (user_vec + pull_vec)

    if user_vec is None:
        return None

    norm = np.linalg.norm(user_vec)
    if norm > 0:
        user_vec = user_vec / norm

    return user_vec


def get_or_compute_profile_anchor_vector(profile):
    """
    Lấy Vector Mỏ Neo (Profile Anchor Vector) từ ChromaDB hoặc tính toán ngay lập tức nếu chưa có.
    """
    if not profile or not profile.get("user_id"):
        return None
    user_id_str = str(profile["user_id"])
    stored = user_profile_collection.get(ids=[user_id_str], include=["embeddings"])
    if len(stored["ids"]) > 0 and stored["embeddings"] is not None and len(stored["embeddings"]) > 0:
        return np.array(stored["embeddings"][0], dtype=np.float32)

    # Nếu chưa có trong VectorDB, nạp ngay
    text = format_user_profile_text(profile)
    vec = embedding_model.encode(text, normalize_embeddings=True)
    vec_arr = np.array(vec, dtype=np.float32)
    user_profile_collection.upsert(
        ids=[user_id_str],
        embeddings=[vec_arr.tolist()],
        metadatas=[{
            "full_name": profile.get("full_name") or "",
            "city": profile.get("city") or "",
            "gender": profile.get("gender") or "",
            "categories": profile.get("preferred_categories") or ""
        }],
        documents=[text]
    )
    return vec_arr


def compute_hybrid_user_vector(user_id, profile, user_logs, ref_time=None):
    """
    Tính Vector người dùng kết hợp (Phương án 3: Profile Anchor Vector + Behavioral Drift):
    - u_profile: Vector mỏ neo từ thông tin cá nhân (tuổi, giới tính, thành phố, sở thích danh mục).
    - u_behavior: Vector centroid trôi theo các hành vi gần đây (VIEW, CLICK, SEARCH_CLICK, BOOK...).
    - Công thức suy biến trọng số mỏ neo theo số lượng tương tác N (Rocchio Relevance Feedback):
        alpha(N) = 1.0 / (1.0 + 0.3 * N)
        u_final = Normalize( alpha * u_profile + (1 - alpha) * u_behavior )
    """
    profile_vec = get_or_compute_profile_anchor_vector(profile) if profile else None
    behavior_vec = build_user_vector(user_logs, ref_time=ref_time) if user_logs else None

    if profile_vec is not None and behavior_vec is not None:
        n = len(user_logs)
        alpha = 1.0 / (1.0 + 0.3 * n)
        hybrid_vec = alpha * profile_vec + (1.0 - alpha) * behavior_vec
        norm = np.linalg.norm(hybrid_vec)
        if norm > 0:
            hybrid_vec = hybrid_vec / norm
        return hybrid_vec, "HYBRID_ROCCHIO_DRIFT"

    if behavior_vec is not None:
        return behavior_vec, "BEHAVIOR_ONLY"

    if profile_vec is not None:
        return profile_vec, "PROFILE_ANCHOR_COLD_START"

    return None, "POPULAR_FALLBACK"


def rank_candidates_hybrid(user_id, profile, user_logs, candidate_events, top_k=10, page_size=5, max_per_cat_page=2):
    """
    Chấm điểm danh sách sự kiện ứng viên theo kiến trúc Multi-Interest (Đa Vector) kết hợp Phân trang & Đa dạng hóa (Diversity / Serendipity):
    1. Vector Hành vi lâu dài (u_behavior): Tổng hợp từ toàn bộ lịch sử (VIEW, CLICK, BOOK...).
    2. Vector Ý định phiên gần nhất (u_recent): Chiết xuất từ 1-3 tương tác mới nhất (Session Recency Intent).
    3. Vector Hồ sơ mỏ neo (u_profile): Chiết xuất từ thông tin nhân khẩu và sở thích khai báo.

    Quy tắc tính điểm & Đa dạng hóa:
    - TasteScore(e) = max(cosine(u_behavior, e), cosine(u_profile, e), cosine(u_recent, e)) (Max-Pooling)
    - SessionIntentBonus = +0.15 * max(0, cosine(u_recent, e)) nếu tương đồng cao với sự kiện vừa xem (> 0.50)
    - CityBonus = +0.20 nếu cùng thành phố
    - Diversity Re-ranking (Soft MMR / Category Quota): Phân trang thông minh (Page 1 và Page 2), giới hạn tối đa 2 sự kiện/thể loại mỗi trang để tránh độc tôn "vector cứng", giúp các sự kiện khác có cơ hội chen chân vào gợi ý.
    """
    if not candidate_events:
        return [], "NO_CANDIDATES"

    # Lấy 3 vector độc lập
    profile_vec = get_or_compute_profile_anchor_vector(profile) if profile else None
    behavior_vec = build_user_vector(user_logs) if user_logs else None

    # Vector ý định phiên gần nhất (Short-term Session Intent) từ 1-3 hành vi mới nhất
    recent_logs = user_logs[-3:] if (user_logs and len(user_logs) >= 3) else user_logs
    recent_vec = build_user_vector(recent_logs) if recent_logs else None

    # Xác định chiến lược đề xuất
    if behavior_vec is not None and profile_vec is not None:
        strategy = "MULTI_INTEREST_DIVERSIFIED"
    elif behavior_vec is not None:
        strategy = "BEHAVIOR_DIVERSIFIED"
    elif profile_vec is not None:
        strategy = "PROFILE_COLD_START"
    else:
        return [], "POPULAR_FALLBACK"

    candidate_ids = [str(ev["event_id"]) for ev in candidate_events]
    candidates = event_collection.get(ids=candidate_ids, include=["embeddings", "metadatas"])
    if not candidates["ids"]:
        return [], strategy

    user_city = (profile.get("city") or "").strip().lower() if profile else ""

    scored_events = []
    for eid, emb, meta in zip(candidates["ids"], candidates["embeddings"], candidates["metadatas"]):
        ev_vec = np.array(emb, dtype=np.float32)

        # 1. Tính độ tương đồng với từng vector của người dùng
        sim_behavior = float(np.dot(behavior_vec, ev_vec)) if behavior_vec is not None else -1.0
        sim_profile = float(np.dot(profile_vec, ev_vec)) if profile_vec is not None else -1.0
        sim_recent = float(np.dot(recent_vec, ev_vec)) if recent_vec is not None else -1.0

        # 2. Session Recency Intent: Đẩy mạnh các sự kiện liên quan đến ý định vừa xem gần nhất
        recent_bonus = 0.15 * max(0.0, sim_recent) if (sim_recent > 0.50) else 0.0

        # 3. Max-Pooling: Lấy điểm cao nhất giữa các gu sở thích
        taste_score = max(sim_behavior, sim_profile, sim_recent)

        # 4. Ưu tiên địa lý (+0.20 nếu cùng thành phố)
        ev_city = (meta.get("city") or "").strip().lower()
        city_bonus = 0.20 if (user_city and ev_city and user_city == ev_city) else 0.0

        raw_score = taste_score + city_bonus + recent_bonus

        # Xác định nguồn thúc đẩy chính của sự kiện
        matched_by = "BEHAVIOR"
        if recent_bonus > 0 and sim_recent >= max(sim_behavior, sim_profile):
            matched_by = "RECENT_INTENT"
        elif sim_profile > sim_behavior:
            matched_by = "PROFILE"

        # Chuẩn hóa điểm số hiển thị sang khoảng [0.55 - 0.98] cho đẹp mắt trên UI
        display_score = round(min(0.98, max(0.55, raw_score / 1.25)), 4)

        scored_events.append({
            "event_id": int(eid),
            "title": meta.get("title", ""),
            "category": meta.get("category", ""),
            "city": meta.get("city", ""),
            "sim_behavior": round(sim_behavior, 4) if sim_behavior >= 0 else None,
            "sim_profile": round(sim_profile, 4) if sim_profile >= 0 else None,
            "sim_recent": round(sim_recent, 4) if sim_recent >= 0 else None,
            "taste_score": round(taste_score, 4),
            "city_bonus": city_bonus,
            "recent_bonus": round(recent_bonus, 4),
            "matched_by": matched_by,
            "raw_score": round(raw_score, 4),
            "similarity_score": display_score
        })

    # Sắp xếp sơ bộ theo raw_score giảm dần
    scored_events.sort(key=lambda x: x["raw_score"], reverse=True)

    # 5. Phân trang & Đa dạng hóa (Diversity / Serendipity Quota Allocation)
    final_recs = []
    pool = list(scored_events)

    num_pages = max(1, (top_k + page_size - 1) // page_size)
    for _ in range(num_pages):
        page_slots_needed = min(page_size, top_k - len(final_recs))
        page_cat_counts = Counter()
        page_selected = []
        unselected_pool = []

        for item in pool:
            cat = item["category"]
            if len(page_selected) < page_slots_needed and page_cat_counts[cat] < max_per_cat_page:
                page_selected.append(item)
                page_cat_counts[cat] += 1
            else:
                unselected_pool.append(item)

        # Nếu hạn mức quá chặt không lấp đầy trang, nạp các ứng viên tốt nhất còn lại
        while len(page_selected) < page_slots_needed and unselected_pool:
            item = unselected_pool.pop(0)
            page_selected.append(item)

        final_recs.extend(page_selected)
        pool = unselected_pool

    return final_recs[:top_k], strategy


def embed_user_from_interests(interests_text: str):
    """
    Tạo User Embedding từ mô tả sở thích (dùng cho Cold Start khi khách hàng mới đăng ký):
    Ví dụ: 'Thích âm nhạc acoustic, nhạc rap, sự kiện công nghệ AI, marathon'
    Trả về Vector 384 chiều đã chuẩn hóa L2.
    """
    if not interests_text or not interests_text.strip():
        return None
    vec = embedding_model.encode(interests_text.strip(), normalize_embeddings=True)
    return np.array(vec, dtype=np.float32)


def get_user_embedding_summary(user_logs, ref_time=None):
    """
    Trả về thông tin chi tiết của User Embedding:
    - vector: numpy array 384 chiều (hoặc None)
    - active_weights: trọng số đóng góp của từng sự kiện mà user đã tương tác
    - total_events_contributed: số sự kiện đóng góp
    """
    if not user_logs:
        return None, [], 0

    if ref_time is None:
        ref_time = datetime.utcnow()

    interacted_ids = list({str(log["event_id"]) for log in user_logs})
    stored = event_collection.get(ids=interacted_ids, include=["embeddings", "metadatas"])

    if not stored["ids"]:
        return None, [], 0

    vec_lookup = {
        eid: np.array(emb, dtype=np.float32)
        for eid, emb in zip(stored["ids"], stored["embeddings"])
    }
    meta_lookup = {
        eid: meta
        for eid, meta in zip(stored["ids"], stored["metadatas"])
    }

    user_vec = None
    contributions = []

    for log in user_logs:
        eid = str(log["event_id"])
        if eid not in vec_lookup:
            continue

        weight = calculate_single_interaction_weight(
            action_type=log["action_type"],
            dwell_seconds=log.get("dwell_seconds", 0),
            action_time=log["action_time"],
            event_end_time=log.get("event_end_time"),
            ref_time=ref_time
        )

        pull_vec = weight * vec_lookup[eid]
        user_vec = pull_vec if user_vec is None else (user_vec + pull_vec)

        meta = meta_lookup.get(eid, {})
        contributions.append({
            "event_id": int(eid),
            "event_title": meta.get("title", f"Event #{eid}"),
            "category": meta.get("category", "Unknown"),
            "action_type": log["action_type"],
            "dwell_seconds": log.get("dwell_seconds", 0),
            "effective_weight": round(float(weight), 4)
        })

    if user_vec is None:
        return None, [], 0

    norm = np.linalg.norm(user_vec)
    if norm > 0:
        user_vec = user_vec / norm

    return user_vec, contributions, len(contributions)


def rank_candidates_for_user(user_logs, candidate_ids, top_k=6):
    """
    Tính điểm tương đồng Cosine giữa User Vector và các sự kiện đang mở bán.
    Trả về Top K sự kiện gần nhất.
    """
    user_vec = build_user_vector(user_logs)
    if user_vec is None or not candidate_ids:
        return []

    candidates = event_collection.get(ids=candidate_ids, include=["embeddings", "metadatas"])
    if not candidates["ids"]:
        return []

    scored_events = []
    for eid, emb, meta in zip(candidates["ids"], candidates["embeddings"], candidates["metadatas"]):
        ev_vec = np.array(emb, dtype=np.float32)
        similarity = float(np.dot(user_vec, ev_vec))
        scored_events.append({
            "event_id": int(eid),
            "title": meta["title"],
            "category": meta["category"],
            "city": meta["city"],
            "similarity_score": round(similarity, 4)
        })

    scored_events.sort(key=lambda x: x["similarity_score"], reverse=True)
    return scored_events[:top_k]


def evaluate_offline_history(all_user_logs, top_k=6):
    """
    Chấm điểm Offline (Leave-Last-Out) dựa trên lịch sử Database:
    Giấu hành động cuối cùng của mỗi User đi làm đáp án (Target), dùng các hành động trước đó
    để kéo vector và kiểm tra xem đáp án có lọt vào Top K card gợi ý hay không.
    """
    all_data = event_collection.get(include=["embeddings", "metadatas"])
    if not all_data["ids"]:
        return {"error": "Chưa có vector sự kiện nào trong ChromaDB."}

    all_ids = all_data["ids"]
    all_vecs = [np.array(e, dtype=np.float32) for e in all_data["embeddings"]]
    meta_map = {eid: m for eid, m in zip(all_data["ids"], all_data["metadatas"])}

    tested_users = 0
    hits = 0
    rr_sum = 0.0
    ndcg_sum = 0.0
    details = []

    for user_id, logs in all_user_logs.items():
        if len(logs) < 2:
            continue

        history_logs = logs[:-1]
        target_log = logs[-1]
        target_id = str(target_log["event_id"])
        eval_time = target_log["action_time"]

        user_vec = build_user_vector(history_logs, ref_time=eval_time)
        if user_vec is None:
            continue

        scores = []
        for eid, ev_vec in zip(all_ids, all_vecs):
            sim = float(np.dot(user_vec, ev_vec))
            scores.append((eid, sim))

        scores.sort(key=lambda x: x[1], reverse=True)
        top_k_ids = [x[0] for x in scores[:top_k]]

        tested_users += 1
        is_hit = target_id in top_k_ids
        rank = top_k_ids.index(target_id) + 1 if is_hit else None

        if is_hit:
            hits += 1
            rr_sum += 1.0 / rank
            ndcg_sum += 1.0 / math.log2(rank + 1)

        details.append({
            "user_id": user_id,
            "history_actions_used": len(history_logs),
            "target_event_id": int(target_id),
            "target_event_title": meta_map.get(target_id, {}).get("title", "Unknown"),
            "top_k_predicted_ids": [int(x) for x in top_k_ids],
            "is_hit": is_hit,
            "hit_rank": rank
        })

    if tested_users == 0:
        return {
            "tested_users": 0,
            "message": "Cần ít nhất 1 user có từ 2 tương tác trở lên để chạy kiểm tra Offline."
        }

    return {
        "top_k": top_k,
        "tested_users": tested_users,
        "hit_rate": round(hits / tested_users, 4),
        "hit_rate_percent": f"{round((hits / tested_users) * 100, 2)}%",
        "mrr_score": round(rr_sum / tested_users, 4),
        "ndcg_score": round(ndcg_sum / tested_users, 4),
        "details": details
    }


def export_2d_vector_map(user_logs_dict=None):
    """
    Giảm chiều các vector sự kiện (và vector của các user) từ 384 chiều xuống 2D (x, y)
    bằng thuật toán PCA để hiển thị biểu đồ trực quan trên trang Web Admin.
    """
    stored = event_collection.get(include=["embeddings", "metadatas"])
    if len(stored["ids"]) < 2:
        return {"events": [], "users": []}

    event_vecs = [np.array(e, dtype=np.float32) for e in stored["embeddings"]]
    user_ids = []
    user_vecs = []

    if user_logs_dict:
        for uid, logs in user_logs_dict.items():
            u_vec = build_user_vector(logs)
            if u_vec is not None:
                user_ids.append(uid)
                user_vecs.append(u_vec)

    combined_matrix = np.vstack(event_vecs + user_vecs) if user_vecs else np.vstack(event_vecs)
    pca = PCA(n_components=2)
    coords_2d = pca.fit_transform(combined_matrix)

    num_events = len(stored["ids"])
    event_points = []
    for i in range(num_events):
        event_points.append({
            "event_id": int(stored["ids"][i]),
            "title": stored["metadatas"][i]["title"],
            "category": stored["metadatas"][i]["category"],
            "x": round(float(coords_2d[i][0]), 4),
            "y": round(float(coords_2d[i][1]), 4)
        })

    user_points = []
    for j, uid in enumerate(user_ids):
        idx = num_events + j
        user_points.append({
            "user_id": uid,
            "x": round(float(coords_2d[idx][0]), 4),
            "y": round(float(coords_2d[idx][1]), 4)
        })

    return {
        "total_events": num_events,
        "total_users_plotted": len(user_points),
        "events": event_points,
        "users": user_points
    }
