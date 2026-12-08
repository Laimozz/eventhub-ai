# Công thức điểm yêu thích (không dùng vector user)

Mỗi cặp (user, sự kiện) có 1 **điểm yêu thích**. Điểm được cộng khi user xem, đặt vé hoặc mua vé sự kiện, bị trừ nhẹ khi user lướt qua sự kiện được gợi ý để bấm sự kiện khác (sự kiện được bấm được cộng đúng bấy nhiêu), và tự giảm dần theo thời gian.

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

## 1c. Điểm thưởng khi bấm từ kết quả tìm kiếm (SEARCH)

- User đã đăng nhập gõ tìm kiếm (ô tìm kiếm trên cùng hoặc trang Khám phá): AI service mở 1 **phiên tìm kiếm** (log `SHOW` với `kind = SEARCH`) và trả `session_id` cho frontend.
- User bấm vào 1 kết quả, frontend gửi kèm `session_id` trong log `VIEW`. Nếu xem từ `MISCLICK_SECONDS = 3` giây trở lên: **cộng thêm `SEARCH_CLICK_SCORE = 6`** ngoài điểm xem.
- Lý do: user tự mô tả cái mình muốn rồi chọn đúng sự kiện đó là tín hiệu rất mạnh, chỉ thua mua vé: `CHECKOUT 4 < SEARCH 6 < BUY 10`.
- Chống cộng nhiều lần: mỗi sự kiện chỉ được thưởng 1 lần trong lúc còn phiên tìm kiếm mở (30 phút). Tìm lại rồi bấm lại không cộng thêm.
- Phiên tìm kiếm khi đóng **không trừ điểm** các kết quả không được bấm.

## 2. Điểm trừ khi bỏ qua gợi ý (SKIP), theo số lần bấm "Xem thêm"

### Mục "Gợi ý cho bạn" (`GET /recommend/feed?part_of_sections=&session_id=`)

- **Part 0** (lần hiện đầu): 6 sự kiện điểm cao nhất (`get_user_score_list`, trong `get_feed_page`) + 6 sự kiện giống chúng. **6 sự kiện điểm cao nhất là gốc** của cả phiên.
- Cùng lúc, server chuẩn bị sẵn `PREPARE_EVENT_FOR_NEXT_PART = 3` part tiếp theo (3 × 12 = 36 sự kiện) trong bộ nhớ tạm.
- Mỗi lần bấm **"Xem thêm"**, frontend gửi `part_of_sections` + 1. Server lấy 12 sự kiện từ bộ nhớ tạm. Còn dưới 12 thì nạp thêm 36 sự kiện tiếp theo.
- **Lấy "từ sự kiện thứ 43 trở đi" bằng cách nào:** `prepare_next_events(feed_data, 36)` gọi `get_similarity_to_events(gốc, trọng số)`. Hàm nhân ma trận một lần (mọi sự kiện × 6 gốc), xếp theo điểm giống, bỏ các sự kiện đã lấy, rồi lấy 36 cái đầu. Gốc cố định nên thứ tự không đổi; bỏ các cái đã lấy thì phần còn lại chính là phần tiếp theo. Không dùng "vị trí bắt đầu" vì giữa 2 lần nạp có sự kiện kết thúc hoặc mới tạo, đếm vị trí sẽ bị lặp hoặc sót.
- Hết sự kiện giống thì lấp bằng sự kiện hot, rồi sự kiện sắp diễn ra.
- Bộ nhớ tạm: dict trong RAM của AI service, mỗi phiên vài chục số nguyên, tự xóa sau 30 phút. Chỉ đọc/ghi ở bước 1 và bước 4 của `get_feed_page` (có khóa), khi chạy nhiều process/nhiều máy thì đổi 2 chỗ này sang Redis.

### Khi nào phiên kết thúc

- User **mở lại mục "Gợi ý cho bạn"** (F5, bấm vào sự kiện rồi quay lại trang chủ) → part 0 mới → phiên cũ đóng sau `FEED_CLOSE_GRACE_SECONDS = 60` giây (chờ log `VIEW` của sự kiện vừa xem tới kịp, vì frontend gửi log đó lúc rời trang chi tiết).
- Dự phòng: 30 phút sau lần tải part cuối (user bỏ đi).
- Số part dùng để trừ điểm lấy từ log `SHOW` do server ghi (mỗi part 1 log), không tin số client gửi.

### Công thức

- **Không bấm card nào**: không đổi điểm.
- **Có bấm**: `D` = part sâu nhất có card được bấm. Card bị lướt qua ở part `k ≤ D` bị trừ; phải bấm "Xem thêm" càng nhiều lần thì card ở trên càng bị trừ nặng. Card ở part sau `D` không bị trừ. Tổng phần bị trừ được **chia đều cộng cho các card được bấm**, tổng thay đổi của phiên luôn bằng 0.

```
điểm trừ card lướt qua ở part k = SKIP_MINUS_SCORE × (D − k + 1)        (SKIP_MINUS_SCORE = 0.02)
điểm cộng card được bấm         = tổng điểm trừ của phiên / số card được bấm
```

Ví dụ (12 card / part):

| User bấm card ở | Card part 0 | Card part 1 | Card part 2 | Card được bấm |
|---|---|---|---|---|
| part 0 (D = 0) | −0.02 | không trừ | không trừ | +0.22 |
| part 1 (D = 1) | −0.04 | −0.02 | không trừ | +0.70 |
| part 2 (D = 2) | −0.06 | −0.04 | −0.02 | +1.42 |

Lý do:
- Không bấm chưa chắc là không thích. Nhưng user đã bấm "Xem thêm" 2 lần rồi mới chọn được 1 sự kiện ở part 2 thì 12 sự kiện part 0 rõ ràng không hợp, nên bị trừ nặng nhất (gấp 3 lần part 2).
- Chỉ so sánh khi user **đã chọn**: card được bấm "thắng" các card bị lướt qua trong cùng phiên. Trừ mà không cộng làm mọi điểm trôi dần xuống âm. Bản cũ (trừ 0.3 kể cả khi không bấm gì) khi test tải lại trang chủ 56 lần đã làm cả 28 sự kiện của 1 user bị điểm âm, 3 mục gợi ý đều trống.
- Chỉ sự kiện có điểm **dưới `HIDE_BELOW_SCORE = −0.5`** mới bị loại khỏi gợi ý. Hơi âm thì chỉ xếp sau.
- Phiên cũ (trước khi có part) đọc lại được: coi như cả phiên là 1 part.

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
`điểm A = 2.0 * 0.5 + 3.0 = 4.0`. Thêm 1 lần A ở card 1 bị lướt qua trong khi user bấm card khác: `4.0 - 0.1 = 3.9`.

## 6. Các API gợi ý

| API | Cách tính | Điều kiện |
|---|---|---|
| `GET /recommend/feed` | Mục "Gợi ý cho bạn" ở trang chủ (chi tiết ở mục 2): part 0 = 6 sự kiện điểm cao nhất + 6 sự kiện giống chúng nhất, bấm "Xem thêm" ra 12 sự kiện tiếp, giống ít dần. Điểm giống = Σ (trọng_số_gốc × cosine(vector gốc, vector ứng viên)) / Σ trọng_số_gốc, **chỉ dựa vào embedding** (xem docs/EMBEDDING_VA_TIM_KIEM.md). Hết sự kiện giống thì lấy sự kiện hot (vé đã bán / số ngày mở bán), rồi sự kiện sắp diễn ra | Chưa kết thúc (`end_time > bây giờ`, trạng thái `APPROVED` hoặc `ONGOING`), bỏ sự kiện đã mua và sự kiện điểm âm. Khách chưa đăng nhập chỉ có sự kiện hot / sắp diễn ra |
| `GET /recommend/similar/{event_id}` | Sự kiện có cosine lớn nhất với 1 sự kiện (mục "Có thể bạn cũng thích" ở trang chi tiết) | Chưa kết thúc |

Sự kiện gốc **có thể đã kết thúc**: user vừa xem 1 concert đã diễn ra vẫn cho thấy họ thích concert. Còn sự kiện được gợi ý thì luôn phải chưa kết thúc.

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
