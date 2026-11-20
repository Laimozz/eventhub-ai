# Công thức điểm yêu thích (không dùng vector user)

Mỗi cặp (user, sự kiện) có 1 **điểm yêu thích**. Điểm được cộng khi user xem, đặt vé hoặc mua vé sự kiện, bị trừ khi user bỏ qua sự kiện được gợi ý, và tự giảm dần theo thời gian.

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

**Chống F5 (xem lặp lại):** xem lại cùng 1 sự kiện trong `VIEW_REPEAT_MINUTES = 30` phút thì chỉ tính **lần xem có điểm cao nhất**. Ví dụ lần 1 xem 5 giây (1.08 điểm), lần 2 xem 120 giây (3 điểm): lần 2 chỉ cộng thêm 3 − 1.08 = 1.92. Các lần sau không xem lâu hơn thì không cộng gì. Quá 30 phút thì tính như lần xem mới.

Lý do: nếu cộng mọi lần xem, user mở lại 1 sự kiện 20 lần sẽ có 60 điểm, gấp 6 lần 1 lượt mua vé. Đây là lựa chọn riêng của dự án để chống spam (Algolia vẫn cộng mọi lần lặp, Amazon Personalize không nói rõ), mượn khái niệm "phiên 30 phút" của các công cụ phân tích web.

## 1b. Điểm cộng khi đặt vé (CHECKOUT) và mua vé (BUY)

| Hành động | Ai gửi log | Điểm |
|---|---|---|
| `VIEW` (xem trang chi tiết) | frontend, khi rời trang | 0.2 đến 3.0 |
| `CHECKOUT` (bắt đầu đặt vé, booking `PENDING`) | backend | `CHECKOUT_SCORE = 4` |
| `BUY` (thanh toán thành công, booking `PAID`) | backend, gửi đúng 1 lần | `BUY_SCORE = 10`, đánh dấu `bought = true` |

Lý do chọn số:
- Bắt đầu đặt vé (4) lớn hơn bất kỳ 1 lần xem nào (tối đa 3), vì user đã chọn vé, tức là ý định rõ hơn chỉ xem.
- Mua vé (10) bằng khoảng 3 lần xem rất kỹ cộng 1 lần đặt vé. Vì vậy sự kiện vừa mua gần như chắc chắn đứng đầu điểm và được dùng làm **sự kiện gốc** cho phần "liên quan".
- Một user mua vé thường đã có cả VIEW và CHECKOUT trước đó, nên tổng điểm thường khoảng 14 đến 17.

Sự kiện đã mua (`bought = true`):
- **Không hiện lại** ở phần "đang quan tâm" và "đang hot", vì user đã có vé rồi. Muốn vẫn hiện thì đặt `HIDE_BOUGHT_EVENTS = False`.
- **Vẫn là sự kiện gốc** của phần "liên quan". Ví dụ user mua vé concert, phần "liên quan" sẽ đưa ra các sự kiện có nội dung giống nhất theo embedding (các concert, lễ hội âm nhạc khác).
- **Nhớ `BUY_MEMORY_DAYS = 90` ngày:** sự kiện mua trong 90 ngày gần đây luôn là sự kiện gốc (trọng số 1) của phần "liên quan", dù điểm đã giảm thấp. Lý do: user chỉ mua 1 đến 3 lần mỗi năm, nếu chỉ dựa vào điểm (10 điểm sau 5 tuần còn dưới 0.5) thì gu của họ bị quên quá nhanh. Algolia cũng tính hồ sơ sở thích từ hành vi 90 ngày gần nhất.
- Điểm vẫn giảm dần theo ngày như mọi điểm khác: 10 điểm sau 1 tuần còn 5. Sau 90 ngày thì sự kiện đã mua chỉ còn ảnh hưởng qua điểm.

Các hành vi khác của user mà mình đã cân nhắc nhưng **không** tính điểm:

| Hành vi | Vì sao không tính |
|---|---|
| Thanh toán thất bại / hết hạn giữ vé (`FAILED`, `EXPIRED`) | Thường do lỗi thẻ hoặc hết giờ, không phải do không thích. Điểm `CHECKOUT` đã cộng là đủ |
| Hoàn tiền | Trong EventHub, hoàn tiền xảy ra khi nhà tổ chức hủy sự kiện, không phải do user đổi ý |
| Tìm kiếm / lọc theo thành phố, thể loại | Không gắn với 1 sự kiện cụ thể. User bấm vào kết quả tìm kiếm thì đã có log `VIEW` |
| Check-in tại sự kiện | Diễn ra lúc sự kiện đang chạy, đã có điểm `BUY` từ trước |

## 2. Điểm trừ khi bỏ qua gợi ý (SKIP)

- Mỗi lần API gợi ý trả kết quả cho user đã đăng nhập, hệ thống tạo 1 **phiên gợi ý** (`session_id`) và ghi lại danh sách sự kiện đã hiển thị (log `SHOW`, đi qua hàng đợi, không ghi DB).
- Frontend gửi kèm `session_id` khi user bấm vào card trong phiên đó (log `VIEW`). Log `CHECKOUT` và `BUY` có kèm `session_id` cũng được tính là đã bấm.
- Sau `SESSION_CLOSE_MINUTES = 30` phút phiên được đóng: sự kiện nào **được hiển thị mà không được bấm** bị trừ điểm, **ít dần theo vị trí card**:

```
điểm trừ = SKIP_MINUS_SCORE / log2(vị trí card + 1)        (SKIP_MINUS_SCORE = 0.3)
card 1: −0.30 | card 2: −0.19 | card 3: −0.15 | card 4: −0.13 | card 5: −0.12 | card 6: −0.11
```

Lý do: không bấm chưa chắc là không thích, card ở dưới có thể user chưa nhìn tới (position bias). Hệ số `1 / log2(vị trí + 1)` là hệ số chiết khấu theo vị trí của chỉ số NDCG. Amazon Personalize cũng làm cho sự kiện đã hiển thị mà không được chọn "less frequently recommended".

Mức trừ tối đa 0.3 nhỏ hơn nhiều so với 1 lần xem (≥ 1 điểm), nên 1 lần bỏ qua không xóa được sự quan tâm thật. Nhưng nếu user bị gợi ý 5 đến 10 lần mà vẫn không bấm thì sự kiện đó tụt hạng rồi bị điểm âm. Sự kiện điểm âm bị loại khỏi cả 3 nhóm gợi ý.

## 3. Giảm theo thời gian

```
điểm_bây_giờ = điểm_lúc_lưu * 0.5 ^ (số_ngày_trôi_qua / DAYS_TO_HALF_SCORE)
```

Với `DAYS_TO_HALF_SCORE = 7`: lượt xem hôm qua còn khoảng 91%, 1 tuần trước còn 50%, 1 tháng trước còn khoảng 5%. Lượt xem gần đây vì vậy luôn nặng hơn lượt xem cũ. Điểm trừ (skip) cũng giảm dần nên user không bị "phạt" mãi.

## 4. Cách lưu: mỗi sự kiện chủ yếu cần 2 số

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
| `GET /recommend/interest/{user_id}` | Sự kiện có điểm yêu thích ≥ `MIN_INTEREST_SCORE`, điểm cao trước | Chưa kết thúc (`end_time > bây giờ`, trạng thái `APPROVED` hoặc `ONGOING`), chưa mua |
| `GET /recommend/related/{user_id}` | Sự kiện gốc: tối đa 3 sự kiện mua trong 90 ngày (trọng số 1) và 3 sự kiện điểm cao nhất (trọng số = điểm / điểm cao nhất). Điểm liên quan của ứng viên = Σ (trọng_số_gốc × cosine(vector gốc, vector ứng viên)) / Σ trọng_số_gốc. **Chỉ dựa vào embedding**, không có luật cộng điểm theo thể loại, nhà tổ chức hay thành phố (xem docs/EMBEDDING_VA_TIM_KIEM.md) | Chưa kết thúc, bỏ các sự kiện đã nằm trong nhóm "đang quan tâm", sự kiện đã mua và sự kiện điểm âm |
| `GET /recommend/hot` | Số vé đã bán / số ngày đã mở bán (tối thiểu 1 ngày), lấy top | Chưa kết thúc, bỏ sự kiện điểm âm và sự kiện đã mua của user (nếu đã đăng nhập) |

Sự kiện gốc ở nhóm "liên quan" **có thể đã kết thúc**: user vừa xem 1 concert đã diễn ra vẫn cho thấy họ thích concert. Còn sự kiện được gợi ý thì luôn phải chưa kết thúc.

## 7. Đối chiếu với các hệ thống khác

| Điểm trong công thức | Hệ thống / nguồn tham khảo |
|---|---|
| Trọng số xem 1-3, đặt vé 4, mua 10 | Bằng sáng chế của Amazon dùng xem 1, thêm giỏ 5, mua 10. Ví dụ của Algolia: xem 20, thêm giỏ 70, mua 100. Amazon Personalize: chỉ tỷ lệ giữa các trọng số là quan trọng |
| Điểm theo thời gian xem, có giới hạn | Yi và cộng sự, "Beyond Clicks: Dwell Time for Personalization" (Yahoo, RecSys 2014) |
| Trừ điểm sự kiện được gợi ý mà không bấm | Amazon Personalize (impressions): sự kiện đã hiển thị mà không được chọn sẽ được gợi ý ít hơn |
| Trừ ít dần theo vị trí card | Nghiên cứu về position bias (không bấm chưa chắc là không thích); hệ số lấy từ NDCG |
| Nhớ sự kiện đã mua 90 ngày | Algolia tính hồ sơ sở thích từ hành vi 90 ngày gần nhất |
| Giảm điểm theo half-life 7 ngày | Các nguồn dùng từ vài giờ tới vài tuần, không có chuẩn chung: tham số cần chỉnh theo dữ liệu thật |
| Chống F5 trong 30 phút | Lựa chọn riêng của dự án (mượn khái niệm phiên 30 phút của công cụ phân tích web) |
