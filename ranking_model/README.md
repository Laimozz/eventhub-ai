# Model xếp hạng gợi ý sự kiện (LightGBM LambdaMART)

Luồng gợi ý cũ (quan tâm / liên quan / hot) **lấy ứng viên**, model này **xếp hạng lại** các ứng viên đó.
Train trên dữ liệu thật của Meetup (một nền tảng sự kiện), đã đổi sang đúng dạng bảng của EventHub.

## Chạy theo thứ tự

| Bước | File | Làm gì | Đầu ra |
|---|---|---|---|
| 0 | (tải tay) | Tải bộ dữ liệu Meetup Nashville, giải nén vào `meetup_data/raw` | 7 file CSV gốc |
| 1 | `step1_convert_meetup_data.py` | Đổi dữ liệu Meetup sang bảng EventHub: `categories`, `events`, `users`, `tickets` | `meetup_data/eventhub_format/` |
| 2 | `step2_build_features.py` | Tạo các "lần gợi ý", tính 8 đặc trưng cho từng cặp (user, sự kiện) | `meetup_data/features/features.csv.gz` |
| 3 | `step3_train_ranking.py` (sắp làm) | Train LightGBM, so với các mốc (ngẫu nhiên, phổ biến, độ giống nội dung) | `results/` |

```
cd ranking_model
python step1_convert_meetup_data.py     # vài giây
python step2_build_features.py          # lần đầu khoảng 6 phút (tạo vector 19 nghìn sự kiện), các lần sau khoảng 2,5 phút
```

Mọi con số (số ngày, số mẫu âm...) và đường dẫn nằm trong `ranking_config.py`.

## Thư mục

```
ai_official/
├── eventhub-ai/ranking_model/     <- code (có trong git)
│   ├── README.md
│   ├── ranking_config.py
│   ├── step1_convert_meetup_data.py
│   └── step2_build_features.py
└── meetup_data/                   <- dữ liệu (NGOÀI repo, không đẩy lên GitHub)
    ├── raw/                       <- file gốc từ Kaggle
    ├── eventhub_format/           <- bước 1 tạo ra
    └── features/                  <- bước 2 tạo ra (kèm event_vectors.npz)
```

## Dữ liệu

- Nguồn: [Nashville Meetup Network](https://www.kaggle.com/datasets/stkbailey/nashville-meetup), giấy phép **CC0** (tài sản công cộng).
- 19.307 sự kiện, 24.591 user, 126.813 lượt đăng ký, 31 thể loại, 11/2015 đến 10/2017.
- Đã bỏ tên thật, quê, tọa độ của thành viên ngay ở bước 1.

| Meetup | Bảng EventHub |
|---|---|
| nhóm Meetup | `events.organizer_id` (nhà tổ chức) |
| thể loại của nhóm | `categories`, `events.categories_id` |
| sự kiện | `events(id, name, start_time)`, giờ đổi từ UTC sang giờ địa phương |
| thành viên | `users(id, city)` |
| đăng ký đi (RSVP) | `tickets(users_id, events_id)`, xem như mua vé |

## Cách tạo 1 "lần gợi ý" (bước 2)

- Cứ 7 ngày lấy 1 thời điểm gợi ý T (giống lúc user mở trang chủ).
- Ứng viên: sự kiện diễn ra trong 14 ngày tới.
- Mẫu dương (label = 1): sự kiện user có đăng ký. Mẫu âm (label = 0): 20 sự kiện lấy ngẫu nhiên mà user không đăng ký.
- Lịch sử của user chỉ gồm sự kiện đã diễn ra **trước T**, để model không nhìn thấy tương lai.
- Kết quả: 2.744.271 dòng, 127.724 nhóm (user, thời điểm), 6,9% là mẫu dương.

## 8 đặc trưng

| Đặc trưng | Ý nghĩa | Lấy từ DB EventHub |
|---|---|---|
| `days_until_event` | Còn bao nhiêu ngày đến sự kiện | `events.start_time` |
| `is_weekend` | Sự kiện vào thứ 7 hoặc chủ nhật | `events.start_time` |
| `popularity` | ln(1 + số người khác đăng ký) | đếm `tickets` |
| `category_match_rate` | Tỷ lệ sự kiện trong lịch sử có cùng thể loại | `events.categories_id` |
| `content_similarity` | Cosine lớn nhất với 3 sự kiện gần nhất user đã đăng ký (cùng model embedding của EventHub) | vector sự kiện |
| `user_history_count` | User đã đăng ký bao nhiêu sự kiện | đếm `tickets` |
| `same_organizer_count` | Đã đi bao nhiêu sự kiện của cùng nhà tổ chức | `events.organizer_id` |
| `days_since_first_event` | User hoạt động được bao lâu | `tickets` + `events` |

## Hạn chế (ghi vào báo cáo)

- Meetup có nhiều sự kiện lặp lại hằng tuần (cùng tên, cùng nhóm). Sự kiện EventHub phần lớn chỉ diễn ra 1 lần.
  Vì vậy khi đánh giá phải đo riêng nhóm "nhà tổ chức user chưa đi bao giờ".
- Không có thời điểm đăng ký, nên `popularity` là tổng số người đăng ký cuối cùng (đã trừ chính user đang xét).
- Không có địa điểm sự kiện và tuổi user, nên không có đặc trưng "cùng thành phố" và "tuổi".
- Mẫu âm lấy ngẫu nhiên (bộ dữ liệu không ghi user đã được cho xem những sự kiện nào).
- Dữ liệu ở Mỹ: đây là bước kiểm chứng phương pháp. Khi EventHub có người dùng thật thì chạy lại bước 2 và 3 trên DB EventHub.
