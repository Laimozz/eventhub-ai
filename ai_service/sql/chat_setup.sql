-- =====================================================================================================
-- Chuẩn bị DB cho chatbot AI của nhà tổ chức. Chạy 1 lần bằng: python setup_chat_db.py (trong thư mục ai_service)
-- (file setup_chat_db.py tạo tài khoản ai_readonly với mật khẩu trong .env, rồi chạy file này)
--
-- Ý tưởng bảo mật: câu SQL do AI viết chỉ được chạy bằng tài khoản ai_readonly.
--   1. ai_readonly chỉ được ĐỌC một số bảng (và một số cột của bảng users). Bảng khác: DB báo "permission denied".
--   2. Row Level Security (RLS): mỗi bảng có 1 "bộ lọc" DB tự gắn vào MỌI câu SELECT của ai_readonly,
--      chỉ để lại các dòng thuộc nhà tổ chức đang hỏi (app.organizer_id, do run_llm_sql đặt trước khi chạy).
--      Nên AI viết JOIN bao nhiêu bảng, WHERE thế nào cũng không thấy được dữ liệu của nhà tổ chức khác.
--   3. Không cho gọi set_config: không thể tự đổi app.organizer_id sang id người khác ngay trong câu SELECT.
--
-- Chạy lại nhiều lần vẫn được (dùng IF NOT EXISTS, DROP POLICY IF EXISTS).
-- =====================================================================================================


-- ---------------------------------------------------------------------------------------------------
-- PHẦN 1: 4 bảng mới của chatbot (quota token, gói AI, log câu hỏi)
-- ---------------------------------------------------------------------------------------------------

-- Gói AI bán cho nhà tổ chức (backend bán, AI service chỉ đọc)
CREATE TABLE IF NOT EXISTS ai_plans (
    id SERIAL PRIMARY KEY,
    name VARCHAR(100) NOT NULL,
    monthly_token_limit INTEGER NOT NULL,     -- số token được dùng mỗi tháng
    price NUMERIC(12, 2) NOT NULL,            -- giá gói (VND / tháng)
    created_at TIMESTAMP NOT NULL DEFAULT (CURRENT_TIMESTAMP AT TIME ZONE 'UTC')
);

-- Nhà tổ chức nào đang dùng gói nào, tới khi nào
CREATE TABLE IF NOT EXISTS organizer_ai_subscriptions (
    id SERIAL PRIMARY KEY,
    organizer_id INTEGER NOT NULL REFERENCES users(id),
    ai_plans_id INTEGER NOT NULL REFERENCES ai_plans(id),
    status VARCHAR(20) NOT NULL,              -- ACTIVE / EXPIRED / CANCELED
    start_time TIMESTAMP NOT NULL,
    end_time TIMESTAMP NOT NULL,
    created_at TIMESTAMP NOT NULL DEFAULT (CURRENT_TIMESTAMP AT TIME ZONE 'UTC')
);
CREATE INDEX IF NOT EXISTS idx_organizer_ai_subscriptions_organizer ON organizer_ai_subscriptions (organizer_id, status);

-- Mỗi lần gọi LLM ghi 1 dòng: số token đã dùng (quota = hạn mức tháng - tổng token từ đầu tháng)
CREATE TABLE IF NOT EXISTS ai_usage (
    id SERIAL PRIMARY KEY,
    organizer_id INTEGER NOT NULL REFERENCES users(id),
    ai_conversations_id INTEGER REFERENCES ai_conversations(id),
    input_tokens INTEGER NOT NULL,
    output_tokens INTEGER NOT NULL,
    created_at TIMESTAMP NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_ai_usage_organizer_time ON ai_usage (organizer_id, created_at);

-- Log mỗi câu hỏi: AI trả về gì, SQL chạy ra sao. Để xem lại câu nào AI làm sai, cải thiện prompt. Không hiện cho người dùng
CREATE TABLE IF NOT EXISTS ai_query_logs (
    id SERIAL PRIMARY KEY,
    organizer_id INTEGER NOT NULL REFERENCES users(id),
    ai_conversations_id INTEGER REFERENCES ai_conversations(id),
    question VARCHAR(1000) NOT NULL,
    answer_type VARCHAR(20) NOT NULL,         -- sql / clarify / refuse
    sql_text TEXT NOT NULL,
    status VARCHAR(20) NOT NULL,              -- OK / BLOCKED / SQL_ERROR / CLARIFY / REFUSE
    row_count INTEGER NOT NULL,
    error_text TEXT NOT NULL,
    model_name VARCHAR(100) NOT NULL,
    created_at TIMESTAMP NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_ai_query_logs_organizer_time ON ai_query_logs (organizer_id, created_at);

-- Gói mẫu (chỉ thêm khi bảng còn trống)
INSERT INTO ai_plans (name, monthly_token_limit, price)
SELECT 'Gói AI Cơ bản', 1000000, 99000 WHERE NOT EXISTS (SELECT 1 FROM ai_plans);
INSERT INTO ai_plans (name, monthly_token_limit, price)
SELECT 'Gói AI Nâng cao', 5000000, 399000 WHERE (SELECT count(*) FROM ai_plans) = 1;


-- ---------------------------------------------------------------------------------------------------
-- PHẦN 2: quyền của ai_readonly (tài khoản đã được setup_chat_db.py tạo sẵn)
-- ---------------------------------------------------------------------------------------------------

-- Không được tạo bảng, không được gọi set_config (đổi app.organizer_id)
REVOKE CREATE ON SCHEMA public FROM ai_readonly;
GRANT USAGE ON SCHEMA public TO ai_readonly;
-- set_config mặc định ai cũng gọi được (PUBLIC). Rút quyền của PUBLIC; backend dùng tài khoản postgres (superuser) nên không ảnh hưởng
REVOKE EXECUTE ON FUNCTION set_config(text, text, boolean) FROM PUBLIC;

-- Các bảng được ĐỌC (bảng không có trong danh sách: refresh_tokens, refund_bank_accounts, notifications, ai_*... -> bị từ chối)
GRANT SELECT ON categories, venues, events, ticket_types, event_guests, event_staffs,
                bookings, booking_items, tickets, payments, payment_finances, refunds,
                organizer_wallets, withdrawal_requests, user_event_interactions
TO ai_readonly;
-- Bảng users: chỉ đọc vài cột, KHÔNG có email, số điện thoại, mật khẩu
GRANT SELECT (id, full_name, role, city, gender, date_of_birth) ON users TO ai_readonly;


-- ---------------------------------------------------------------------------------------------------
-- PHẦN 3: Row Level Security - bộ lọc dòng cho từng bảng
--
-- app_organizer_id(): đọc id nhà tổ chức đang hỏi. Chưa đặt thì trả NULL -> mọi bộ lọc ra rỗng (an toàn mặc định).
-- Cách viết bộ lọc nối tiếp nhau: bookings chỉ thấy booking của sự kiện mình (events đã được lọc),
-- booking_items chỉ thấy item của booking mình (bookings đã được lọc)... Mỗi bảng chỉ cần nhìn bảng cha.
-- ---------------------------------------------------------------------------------------------------

CREATE OR REPLACE FUNCTION app_organizer_id() RETURNS INTEGER
LANGUAGE sql STABLE AS
$$ SELECT NULLIF(current_setting('app.organizer_id', true), '')::INTEGER $$;
GRANT EXECUTE ON FUNCTION app_organizer_id() TO ai_readonly;

-- Bảng dùng chung, không phải dữ liệu riêng của ai: thể loại, địa điểm -> không cần bộ lọc

-- Sự kiện: chỉ sự kiện của mình
ALTER TABLE events ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS ai_events ON events;
CREATE POLICY ai_events ON events FOR SELECT TO ai_readonly
    USING (organizer_id = app_organizer_id());

-- Loại vé, khách mời, nhân viên soát vé: thuộc sự kiện của mình
ALTER TABLE ticket_types ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS ai_ticket_types ON ticket_types;
CREATE POLICY ai_ticket_types ON ticket_types FOR SELECT TO ai_readonly
    USING (events_id IN (SELECT id FROM events));

ALTER TABLE event_guests ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS ai_event_guests ON event_guests;
CREATE POLICY ai_event_guests ON event_guests FOR SELECT TO ai_readonly
    USING (events_id IN (SELECT id FROM events));

ALTER TABLE event_staffs ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS ai_event_staffs ON event_staffs;
CREATE POLICY ai_event_staffs ON event_staffs FOR SELECT TO ai_readonly
    USING (events_id IN (SELECT id FROM events));

-- Lượt xem / tương tác của khách với sự kiện của mình
ALTER TABLE user_event_interactions ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS ai_user_event_interactions ON user_event_interactions;
CREATE POLICY ai_user_event_interactions ON user_event_interactions FOR SELECT TO ai_readonly
    USING (events_id IN (SELECT id FROM events));

-- Đơn đặt vé -> chi tiết đơn -> vé, thanh toán -> tiền chia, hoàn tiền: nối tiếp từ sự kiện của mình
ALTER TABLE bookings ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS ai_bookings ON bookings;
CREATE POLICY ai_bookings ON bookings FOR SELECT TO ai_readonly
    USING (events_id IN (SELECT id FROM events));

ALTER TABLE booking_items ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS ai_booking_items ON booking_items;
CREATE POLICY ai_booking_items ON booking_items FOR SELECT TO ai_readonly
    USING (bookings_id IN (SELECT id FROM bookings));

ALTER TABLE tickets ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS ai_tickets ON tickets;
CREATE POLICY ai_tickets ON tickets FOR SELECT TO ai_readonly
    USING (booking_items_id IN (SELECT id FROM booking_items));

ALTER TABLE payments ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS ai_payments ON payments;
CREATE POLICY ai_payments ON payments FOR SELECT TO ai_readonly
    USING (bookings_id IN (SELECT id FROM bookings));

ALTER TABLE payment_finances ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS ai_payment_finances ON payment_finances;
CREATE POLICY ai_payment_finances ON payment_finances FOR SELECT TO ai_readonly
    USING (payments_id IN (SELECT id FROM payments));

ALTER TABLE refunds ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS ai_refunds ON refunds;
CREATE POLICY ai_refunds ON refunds FOR SELECT TO ai_readonly
    USING (payments_id IN (SELECT id FROM payments));

-- Ví và yêu cầu rút tiền của chính mình
ALTER TABLE organizer_wallets ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS ai_organizer_wallets ON organizer_wallets;
CREATE POLICY ai_organizer_wallets ON organizer_wallets FOR SELECT TO ai_readonly
    USING (organizer_id = app_organizer_id());

ALTER TABLE withdrawal_requests ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS ai_withdrawal_requests ON withdrawal_requests;
CREATE POLICY ai_withdrawal_requests ON withdrawal_requests FOR SELECT TO ai_readonly
    USING (organizer_wallets_id IN (SELECT id FROM organizer_wallets));

-- Người dùng: chính mình, khách đã đặt vé sự kiện của mình, nhân viên soát vé sự kiện của mình
ALTER TABLE users ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS ai_users ON users;
CREATE POLICY ai_users ON users FOR SELECT TO ai_readonly
    USING (id = app_organizer_id()
           OR id IN (SELECT users_id FROM bookings)
           OR id IN (SELECT staff_id FROM event_staffs));

-- Lưu ý: bật RLS chỉ ảnh hưởng ai_readonly (các policy đều "TO ai_readonly").
-- Tài khoản postgres của backend là superuser nên bỏ qua RLS, backend chạy như cũ.
