# Công thức điểm yêu thích (không dùng vector user)

Mỗi cặp (user, sự kiện) có 1 **điểm yêu thích**. Điểm được cộng khi user xem sự kiện, bị trừ khi user bỏ qua sự kiện được gợi ý, và tự giảm dần theo thời gian.

## 1. Điểm cộng khi xem (VIEW)

```
nếu số_giây_xem < MISCLICK_SECONDS:   điểm = MISCLICK_SCORE
còn lại:                            điểm = VIEW_SCORE + VIEW_TIME_SCORE_MAX * min(số_giây_xem, VIEW_TIME_MAX_SECONDS) / VIEW_TIME_MAX_SECONDS
```

Với cấu hình mặc định (`VIEW_SCORE = 1`, `VIEW_TIME_SCORE_MAX = 2`, `VIEW_TIME_MAX_SECONDS = 120`, `MISCLICK_SECONDS = 3`, `MISCLICK_SCORE = 0.2`):

| Thời gian xem | Điểm |
|---|---|
| 1 giây (bấm nhầm) | 0.2 |
| 10 giây | 1.17 |
| 60 giây | 2.0 |
| từ 120 giây trở lên | 3.0 (tối đa) |

Lý do: mở trang là có quan tâm (1 điểm), xem càng lâu càng quan tâm nhưng có trần để 1 lần treo tab không đè hết các sự kiện khác. Bấm nhầm thì gần như không tính.

## 2. Điểm trừ khi bỏ qua gợi ý (SKIP)

- Mỗi lần API gợi ý trả kết quả cho user đã đăng nhập, hệ thống tạo 1 **phiên gợi ý** (`session_id`) và ghi lại danh sách sự kiện đã hiển thị (log `SHOW`, đi qua hàng đợi, không ghi DB).
- Frontend gửi kèm `session_id` khi user bấm vào card trong phiên đó (log `VIEW`).
- Sau `SESSION_CLOSE_MINUTES = 30` phút phiên được đóng: sự kiện nào **được hiển thị mà không được bấm** bị trừ `SKIP_MINUS_SCORE = 0.3` điểm.

Mức trừ 0.3 nhỏ hơn nhiều so với 1 lần xem (≥ 1 điểm), nên 1 lần bỏ qua không xóa được sự quan tâm thật. Nhưng nếu user bị gợi ý 5 đến 10 lần mà vẫn không bấm thì sự kiện đó tụt hạng rồi bị điểm âm. Sự kiện điểm âm bị loại khỏi cả 3 nhóm gợi ý.

## 3. Giảm theo thời gian

```
điểm_bây_giờ = điểm_lúc_lưu * 0.5 ^ (số_ngày_trôi_qua / DAYS_TO_HALF_SCORE)
```

Với `DAYS_TO_HALF_SCORE = 7`: lượt xem hôm qua còn khoảng 91%, 1 tuần trước còn 50%, 1 tháng trước còn khoảng 5%. Lượt xem gần đây vì vậy luôn nặng hơn lượt xem cũ. Điểm trừ (skip) cũng giảm dần nên user không bị "phạt" mãi.

## 4. Cách lưu: mỗi sự kiện chỉ cần 2 số

```json
"scores": { "34": {"value": 2.5, "time": 1795146664.4} }
```

Khi có điểm mới tại thời điểm `now`:

```
value = value_cũ * 0.5 ^ ((now - time_cũ) / 86400 / DAYS_TO_HALF_SCORE) + điểm_mới
time  = now
```

Cách này cho kết quả **giống hệt** việc cộng từng lượt xem đã giảm theo tuổi của nó, nhưng không phải lưu lại toàn bộ lịch sử. Điểm nào giảm xuống dưới `SCORE_REMOVE_BELOW = 0.05` (tính cả điểm âm) thì bị xóa khỏi file cho gọn.

## 5. Ví dụ

User xem sự kiện A 60 giây (2.0 điểm), 7 ngày sau xem lại A 120 giây (3.0 điểm):
`điểm A = 2.0 * 0.5 + 3.0 = 4.0`. Thêm 1 lần A được gợi ý mà bị bỏ qua: `4.0 - 0.3 = 3.7`.

## 6. Ba nhóm gợi ý

| API | Cách tính | Điều kiện |
|---|---|---|
| `GET /recommend/interest/{user_id}` | Sự kiện có điểm yêu thích ≥ `MIN_INTEREST_SCORE`, điểm cao trước | Chưa kết thúc (`end_time > bây giờ`, trạng thái `APPROVED` hoặc `ONGOING`) |
| `GET /recommend/related/{user_id}` | Lấy 3 sự kiện điểm cao nhất làm gốc. Điểm liên quan của ứng viên = Σ trọng_số_gốc × (3 nếu cùng thể loại + 2 nếu cùng nhà tổ chức + 1 nếu cùng thành phố + 10 × độ giống chữ do PostgreSQL tính). Trọng số gốc = điểm gốc / điểm gốc cao nhất | Chưa kết thúc, bỏ các sự kiện đã nằm trong nhóm "đang quan tâm" và sự kiện điểm âm |
| `GET /recommend/hot` | Số vé đã bán / số ngày đã mở bán (tối thiểu 1 ngày), lấy top | Chưa kết thúc, bỏ sự kiện điểm âm của user (nếu đã đăng nhập) |

Sự kiện gốc ở nhóm "liên quan" **có thể đã kết thúc**: user vừa xem 1 concert đã diễn ra vẫn cho thấy họ thích concert. Còn sự kiện được gợi ý thì luôn phải chưa kết thúc.
