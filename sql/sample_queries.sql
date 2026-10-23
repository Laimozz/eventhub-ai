-- =================================================================================
-- FILE: sample_queries.sql
-- MỤC ĐÍCH: Các câu lệnh SQL mẫu để Backend Spring Boot hoặc bạn dùng khi test
-- =================================================================================

-- 1. Ghi nhận hành vi của User (Xem sự kiện 45 giây, Like, Share...)
INSERT INTO user_event_interactions (users_id, events_id, interaction_type, dwell_seconds, created_at)
VALUES (1, 10, 'VIEW', 45, CURRENT_TIMESTAMP);

-- 2. Kiểm tra danh sách sự kiện đang chờ AI đồng bộ trong hộp thư
SELECT * FROM event_ai_sync_logs WHERE status = 'PENDING' ORDER BY updated_at DESC;

-- 3. Xem lịch sử các lần AI đưa ra 6 card và kết quả khách bấm vào card thứ mấy
SELECT 
    id AS rec_log_id,
    users_id,
    recommended_ids,
    clicked_event_id,
    hit_rank,
    is_booked,
    created_at
FROM ai_recommendation_logs
ORDER BY created_at DESC;
