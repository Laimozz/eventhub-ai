# BÁO CÁO KHOA HỌC & THIẾT KẾ KIẾN TRÚC HỆ THỐNG
# EVENTHUB AI RECOMMENDATION ENGINE (VERSION 1.0)

**Học phần:** Đồ án Tốt nghiệp / Khóa luận Tốt nghiệp Kỹ sư  
**Đề tài:** Xây dựng Hệ thống Gợi ý Sự kiện Thông minh Đa Sở thích (Multi-Interest) Dựa trên Vector Embedding Ngữ nghĩa, Lực kéo Hành vi và Cơ chế Đa dạng hóa Phân trang  
**Nền tảng ứng dụng:** Hệ thống Quản trị & Phân phối Vé Sự kiện Trực tuyến EventHub  

---

## TÓM TẮT BÁO CÁO (ABSTRACT)

Bài toán gợi ý sự kiện (Event Recommendation) là một trong những nhánh phức tạp nhất của Hệ thống Gợi ý (Recommender Systems - RecSys) do tính chất vòng đời ngắn của sự kiện (thời điểm kết thúc cố định), dữ liệu tương tác thưa thớt (*high sparsity*), tính ràng buộc vị trí địa lý (*spatial constraint*), và vấn đề khởi động nguội (*cold-start problem*). Đặc biệt, các hệ thống gợi ý vector đơn thuần thường rơi vào bẫy **"Vector cứng" (Rigid Vector Stagnation)** hay **Bong bóng lọc (Filter Bubble / Echo Chamber)**: khi người dùng có nhiều tương tác cũ với một thể loại nhất định, vector trọng tâm bị "khóa cứng", khiến các sở thích mới phát sinh hoặc các sự kiện thuộc thể loại khác hoàn toàn không thể chen chân vào danh sách đề xuất.

Để giải quyết triệt để các thách thức trên, đề tài này nghiên cứu và triển khai **EventHub AI Recommendation Engine v1.0** với các đóng góp cốt lõi:
1. **Kiến trúc Đa Sở thích Tối đa (Multi-Interest Max-Pooling Framework):** Tách biệt và tối ưu hóa đồng thời 3 không gian vector độc lập: Vector Hành vi Lâu dài ($\vec{u}_{\text{behavior}}$), Vector Ý định Phiên Gần nhất ($\vec{u}_{\text{recent}}$), và Vector Mỏ neo Hồ sơ ($\vec{u}_{\text{profile}}$), áp dụng Max-Pooling chuẩn công nghiệp (Alibaba MIND, Eventbrite RecSys).
2. **Cơ chế Thúc đẩy Ý định Tức thời (Session Recency Intent Boosting):** Bổ sung điểm thưởng $+0.15$ cho các sự kiện đồng nhất với hành vi vừa phát sinh trong phiên truy cập hiện tại.
3. **Ưu tiên Khoảng cách Địa lý (Spatial Distance / City Location Boost):** Tăng trọng số $+0.20$ cho các sự kiện diễn ra tại cùng thành phố sinh sống của người dùng.
4. **Thuật toán Đa dạng hóa Đề xuất & Phân trang Thông minh (Diversity Re-ranking & Category Quota):** Phân chia danh mục gợi ý thành các trang (Page 1 và Page 2) với hạn mức tối đa 2 sự kiện/thể loại mỗi trang (Soft MMR), giải quyết triệt để tình trạng độc tôn của vector cứng và đáp ứng yêu cầu *"không gợi ý trang này thì trang khác"*.
5. **Cơ chế Đồng bộ Bất đồng bộ Hộp thư (Transactional Outbox Pattern):** Tích hợp kiểm tra vi sai thông minh (*Smart Diff-Check*) giúp hệ thống hoạt động phi phong tỏa (*non-blocking*), an toàn và dễ dàng mở rộng.

---

## 1. ĐẶT VẤN ĐỀ & MỤC TIÊU NGHIÊN CỨU

### 1.1. Thách thức của bài toán Gợi ý Sự kiện
Khác với bài toán gợi ý phim ảnh (Netflix) hay thương mại điện tử (Amazon), gợi ý sự kiện đối mặt với 4 đặc thù nghiêm ngặt:
* **Tính thời điểm (Temporality):** Sự kiện chỉ tồn tại trong một khoảng thời gian nhất định và hết giá trị tham gia ngay sau khi kết thúc (`end_time <= NOW()`). Không được phép gợi ý sự kiện đã diễn ra.
* **Tính ràng buộc địa lý (Locality):** Người dùng sinh sống tại Hà Nội hiếm khi bay vào TP.HCM chỉ để tham dự một buổi workshop công nghệ kéo dài 2 tiếng nếu không có sự quan tâm cực kỳ đột biến.
* **Độ thưa thớt tương tác (Cold-Start & Data Sparsity):** Người dùng trung bình chỉ đặt vé 1–3 lần mỗi năm. Dữ liệu đánh giá (rating) tường minh hầu như không có, chủ yếu dựa trên tín hiệu ngầm (*implicit feedback*): Lượt xem chi tiết (`VIEW`), thời gian dừng lại đọc (`dwell_seconds`), và lượt click card (`CLICK`).
* **Hiện tượng "Vector cứng" (Rigid Vector Stagnation):** Khi một người dùng đã từng mua vé 3–4 sự kiện công nghệ, vector hành vi của họ bị kéo lệch hoàn toàn về cụm công nghệ. Khi người dùng này phát sinh nhu cầu xem sự kiện về Lãnh đạo hoặc Hòa nhạc, điểm Cosine Similarity của các sự kiện mới chỉ đạt ~0.50, hoàn toàn bị đè bẹp bởi điểm ~0.85 của các sự kiện công nghệ. Kết quả là danh sách đề xuất bị đóng băng, mất khả năng khám phá (*lack of serendipity*).

### 1.2. Mục tiêu kỹ thuật của hệ thống
* Xây dựng microservice độc lập bằng **Python / FastAPI** kết hợp cơ sở dữ liệu vector **ChromaDB** và mô hình nhúng ngữ nghĩa chuyên sâu.
* Thiết lập pipeline xử lý thời gian thực với độ trễ phản hồi $P_{99} < 100\text{ms}$.
* Đảm bảo tính cân bằng giữa Khai thác (*Exploitation* - đáp ứng sở thích đã biết) và Khám phá (*Exploration* - gợi ý các sự kiện mới lạ).

---

## 2. KIẾN TRÚC HỆ THỐNG TỔNG THỂ (SYSTEM ARCHITECTURE)

Hệ thống được thiết kế theo mô hình **Event-Driven Microservices** phi tập trung, phân tách rành mạch giữa nghiệp vụ giao dịch (Spring Boot Backend) và tính toán trí tuệ nhân tạo (FastAPI AI Engine).

```mermaid
flowchart TD
    subgraph Client ["Tầng Client & Giao diện"]
        FE["EventHub Frontend (React + Vite)"]
    end

    subgraph Backend ["Tầng Nghiệp vụ (Spring Boot Port 8080)"]
        API["REST Controllers"]
        SVC["Business Services (User, Event, Booking)"]
        OB["AiOutboxService (Smart Diff-Check)"]
    end

    subgraph Database ["Tầng Dữ liệu Lưu trữ (PostgreSQL Port 5433)"]
        TBL_EV["events / venues / categories"]
        TBL_US["users (profile, city, preferences)"]
        TBL_ACT["user_event_interactions (dwell_seconds)"]
        TBL_OB["event_ai_sync_logs & user_ai_sync_logs"]
        TBL_REC["ai_recommendation_logs (hit_rank, feedback)"]
    end

    subgraph AIService ["Tầng Trí tuệ Nhân tạo (FastAPI Port 8000)"]
        SYNC["Background Auto-Sync Worker"]
        EMB["SentenceTransformers Embedding (384-d)"]
        VDB["ChromaDB Vector Store (hnsw:cosine)"]
        CORE["Multi-Interest Max-Pooling & Recency Engine"]
        DIV["Diversity & Pagination Re-ranking Module"]
    end

    FE -->|"1. Tương tác VIEW / CLICK / BOOK"| API
    API --> SVC
    SVC -->|"2. Ghi giao dịch an toàn"| TBL_EV
    SVC -->|"3. Ghi Outbox nếu có thay đổi ngữ nghĩa"| OB
    OB --> TBL_OB
    FE -->|"4. Yêu cầu gợi ý Top 10 kèm phân trang"| CORE

    SYNC -->|"5. Quét định kỳ 10s"| TBL_OB
    SYNC -->|"6. Nạp văn bản mới"| EMB
    EMB -->|"7. Upsert Vector đã L2-Normalize"| VDB

    CORE -->|"8. Lấy Candidate & Profile Vector"| VDB
    CORE -->|"9. Lấy chuỗi Timeline hành vi"| TBL_ACT
    CORE --> DIV
    DIV -->|"10. Trả về Top 10 (Page 1 & 2 đa dạng)"| FE
    CORE -->|"11. Lưu vết mã phiên đề xuất"| TBL_REC
```

---

## 3. CƠ CHẾ BIỂU DIỄN NGỮ NGHĨA & VECTOR HÓA (SEMANTIC EMBEDDING)

### 3.1. Mô hình Embedding nền tảng
Hệ thống sử dụng mô hình học sâu **`sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2`**:
* **Kiến trúc:** 12 lớp Transformer, 384 chiều ẩn (*hidden dimensions*).
* **Đặc tính:** Hỗ trợ đa ngôn ngữ hơn 50 ngôn ngữ, được huấn luyện tối ưu trên ngữ liệu tiếng Việt và tiếng Anh.
* **Chuẩn hóa vector:** Toàn bộ vector nhúng đều được chuẩn hóa theo chuẩn $L_2$:
  $$\|\vec{v}\|_2 = \sqrt{\sum_{k=1}^{384} v_k^2} = 1.0$$
  Nhờ chuẩn hóa $L_2$, phép tính độ tương đồng Cosine giữa hai vector $\vec{u}$ và $\vec{v}$ được rút gọn thành tích vô hướng:
  $$\cos(\vec{u}, \vec{v}) = \frac{\vec{u} \cdot \vec{v}}{\|\vec{u}\|_2 \|\vec{v}\|_2} = \sum_{k=1}^{384} u_k \cdot v_k$$

### 3.2. Biểu diễn Văn bản Sự kiện ($T_{\text{event}}$)
Mỗi sự kiện được trích xuất đa chiều từ các thực thể quan hệ và hợp nhất thành một tài liệu ngữ nghĩa:
$$T_{\text{event}} = \text{"Tên sự kiện: } E_{\text{name}} \text{. Thể loại: } C_{\text{name}} \text{. Nhà tổ chức: } O_{\text{name}} \text{. Khách mời: } G_{\text{list}} \text{. Địa điểm: } V_{\text{city}}, V_{\text{addr}} \text{. Nội dung: } E_{\text{desc}}\text{"}$$
Vector sự kiện được tính bằng:
$$\vec{e} = \text{Normalize}\left( \text{BERT\_Encoder}(T_{\text{event}}) \right) \in \mathbb{R}^{384}$$

---

## 4. KIẾN TRÚC ĐA VECTOR SỞ THÍCH (MULTI-INTEREST MAX-POOLING FRAMEWORK)

Nhằm giải quyết triệt để hiện tượng mất trí nhớ thảm họa (*Catastrophic Forgetting*) và hiện tượng cứng nhắc của vector trung bình, hệ thống xây dựng 3 vector đại diện độc lập cho mỗi người dùng:

### 4.1. Vector Hành vi Lâu dài ($\vec{u}_{\text{behavior}}$)
Được tổng hợp từ toàn bộ chuỗi hành vi trong lịch sử của người dùng $H = \{a_1, a_2, \dots, a_N\}$.

#### 4.1.1. Trọng số hành vi cơ sở ($w_{\text{action}}$)
* **`VIEW` (Xem chi tiết sự kiện):** Trọng số khởi điểm $0.10$. Được bổ sung điểm thưởng thời gian đọc (*dwell time bonus*) lên tới tối đa $+0.30$ nếu người dùng dừng lại nghiền ngẫm nội dung trên 60 giây:
  $$w_{\text{view}} = 0.10 + \min\left(0.30, \frac{\tau}{60.0} \times 0.30\right) \quad (\tau: \text{số giây dừng lại})$$
* **`CLICK` (Bấm từ card gợi ý):** $w_{\text{click}} = 0.25$.
* **`SEARCH_CLICK` (Tìm kiếm chủ động rồi bấm xem):** $w_{\text{search}} = 0.30$.
* **`BOOK` (Đặt vé thành công - Đơn hàng `PAID`):** $w_{\text{book}} = 1.00$ (tín hiệu cam kết tài chính cao nhất).

#### 4.1.2. Hàm suy biến theo thời gian (Exponential Time Decay)
Sở thích của con người thay đổi theo thời gian. Tương tác càng lâu thì mức độ ảnh hưởng đến gu hiện tại càng giảm:
$$d(\Delta t) = \exp(-\lambda \cdot \Delta t) \quad \text{với } \lambda = 0.05$$
Trong đó $\Delta t = \frac{t_{\text{hiện tại}} - t_{\text{tương tác}}}{86400}$ là khoảng cách số ngày đã trôi qua.
* Sau 14 ngày: $d \approx 0.496$ (sức kéo giảm 50%).
* Sau 60 ngày: $d \approx 0.049$ (sức kéo giảm hơn 95%).

#### 4.1.3. Hệ số phạt sự kiện đã kết thúc ($p_{\text{ended}}$)
Nếu sự kiện trong lịch sử đã kết thúc, hệ thống vẫn ghi nhận ngữ nghĩa của nó nhưng áp dụng hệ số giảm $p_{\text{ended}} = 0.70$ (sự kiện chưa kết thúc có $p_{\text{ended}} = 1.00$).

#### 4.1.4. Công thức hợp nhất Vector Hành vi Lâu dài
$$\vec{u}_{\text{behavior}} = \text{Normalize}\left( \sum_{i=1}^{N} \left( w_{\text{action}_i} \times d(\Delta t_i) \times p_{\text{ended}_i} \right) \cdot \vec{e}_i \right)$$

---

### 4.2. Vector Ý định Phiên Gần nhất ($\vec{u}_{\text{recent}}$)
Đây là cải tiến then chốt giúp phá vỡ "vector cứng". Ý định phiên phản ánh nội dung người dùng **vừa mới chủ động tìm kiếm hoặc click vào xem trong vòng 1–3 lượt tương tác mới nhất**:
$$H_{\text{recent}} = \{a_{N-2}, a_{N-1}, a_N\}$$
$$\vec{u}_{\text{recent}} = \text{Normalize}\left( \sum_{j \in H_{\text{recent}}} w_{\text{action}_j} \cdot \vec{e}_j \right)$$

#### Điểm thưởng Ý định Phiên (Session Recency Intent Bonus)
Khi người dùng vừa click vào một sự kiện Lãnh đạo hoặc Khởi nghiệp, nếu sự kiện ứng viên $e$ có độ tương đồng ngữ nghĩa cao với ý định này ($\cos(\vec{u}_{\text{recent}}, \vec{e}) > 0.50$), hệ thống lập tức cấp điểm thưởng:
$$\text{RecentBonus}(e) = \begin{cases} 0.15 \times \cos(\vec{u}_{\text{recent}}, \vec{e}) & \text{nếu } \cos(\vec{u}_{\text{recent}}, \vec{e}) > 0.50 \\ 0.0 & \text{ngược lại} \end{cases}$$
Điểm thưởng này tương đương với giá trị của một lượt đặt vé hoặc ưu tiên địa phương, giúp sự kiện mới lập tức bứt phá lên bảng xếp hạng mà không bị hàng chục lượt log cũ đè chìm.

---

### 4.3. Vector Mỏ neo Hồ sơ ($\vec{u}_{\text{profile}}$) & Giải pháp Cold-Start
Đối với người dùng mới tinh chưa có bất kỳ lịch sử tương tác nào ($N = 0$), hoặc người dùng vừa cập nhật lại hồ sơ sở thích cá nhân, hệ thống khởi tạo **Profile Anchor Vector** từ thông tin nhân khẩu học:
$$T_{\text{profile}} = \text{"Khách hàng } G \text{, } A \text{ tuổi, sinh sống tại } C_{\text{user}} \text{. Sở thích quan tâm: } P_{\text{categories}}\text{"}$$
$$\vec{u}_{\text{profile}} = \text{Normalize}\left( \text{BERT\_Encoder}(T_{\text{profile}}) \right) \in \mathbb{R}^{384}$$

---

### 4.4. Quy tắc Tổng hợp Điểm Gu Sở Thích (Multi-Interest Max-Pooling)
Thay vì sử dụng phép cộng gộp tuyến tính có trọng số khiến sở thích bị hòa tan (*drowned out*), hệ thống áp dụng cơ chế **Max-Pooling**:
$$\text{TasteScore}(e) = \max\left( \cos(\vec{u}_{\text{behavior}}, \vec{e}),\; \cos(\vec{u}_{\text{recent}}, \vec{e}),\; \cos(\vec{u}_{\text{profile}}, \vec{e}) \right)$$
*Ý nghĩa khoa học:* Một sự kiện được đánh giá là phù hợp nếu nó khớp với **bất kỳ một chiều sở thích nào** của người dùng (khớp với thói quen lâu năm, HOẶC khớp với ý định vừa tìm kiếm, HOẶC khớp với sở thích khai báo trong hồ sơ).

---

## 5. TỐI ƯU HÓA KHÔNG GIAN ĐỊA LÝ (SPATIAL DISTANCE / CITY LOCATION BOOST)

Trong bài toán sự kiện thực tế, khoảng cách địa lý đóng vai trò quyết định đến tỷ lệ chuyển đổi vé. Dựa trên các nghiên cứu của ACM RecSys về Event Recommendation, hệ thống tích hợp **City Location Boost**:
$$\text{CityBonus}(e) = \begin{cases} +0.20 & \text{nếu } \text{lower}(\text{city}_u) == \text{lower}(\text{city}_e) \\ 0.0 & \text{ngược lại} \end{cases}$$

Điểm số thô ban đầu của sự kiện ứng viên $e$ được xác định bởi:
$$\text{RawScore}(e) = \text{TasteScore}(e) + \text{RecentBonus}(e) + \text{CityBonus}(e)$$

---

## 6. THUẬT TOÁN ĐA DẠNG HÓA ĐỀ XUẤT & PHÂN TRANG (DIVERSITY RE-RANKING & CATEGORY QUOTA)

### 6.1. Nguyên nhân cốt lõi của hiện tượng "Vector cứng"
Nếu chỉ sắp xếp danh sách ứng viên giảm dần theo $\text{RawScore}(e)$ rồi lấy Top 6 hay Top 10 (*Greedy Top-K Selection*), toàn bộ 10 vị trí đầu tiên sẽ bị độc chiếm bởi một thể loại duy nhất (ví dụ: cả 10 card đều là "Công nghệ & Hội thảo" tại Hà Nội).
Điều này dẫn đến 2 hậu quả tiêu cực:
1. **Thiếu tính đa dạng:** Người dùng cảm thấy nhàm chán và bị ngợp bởi cùng một nhóm nội dung.
2. **Không có cơ hội chen chân:** Dù người dùng vừa bấm xem một triển lãm nghệ thuật hay một giải đấu thể thao, các sự kiện này (điểm ~0.80) vẫn đứng sau 10 sự kiện công nghệ (điểm ~0.95), hoàn toàn không thể xuất hiện trên màn hình.

### 6.2. Thiết kế Thuật toán Soft MMR & Category Capping theo Trang
Hệ thống giải quyết triệt để vấn đề này bằng mô hình phân bổ hạn mức danh mục theo trang:

* **Tham số:** Tổng số đề xuất $K = 10$, kích thước trang $S = 5$ (tương ứng với 2 trang: Trang 1 và Trang 2).
* **Hạn mức thể loại tối đa ($M = 2$):** Trên mỗi trang gồm 5 sự kiện, không một thể loại nào được phép chiếm quá 2 vị trí.

#### Mã giả thuật toán (Pseudocode):

```text
Input: Danh sách ứng viên Candidates đã tính RawScore(e)
Output: Danh sách Top 10 sự kiện FinalRecs được phân bổ đa dạng

1. Sắp xếp Candidates theo RawScore giảm dần thành hàng đợi Pool
2. Khởi tạo FinalRecs = []
3. Với mỗi Trang p từ 1 đến 2:
     Khởi tạo PageSelected = []
     Khởi tạo PageCategoryCounter = Counter()
     Khởi tạo UnselectedPool = []

     Trong khi PageSelected chưa đủ 5 phần tử và Pool còn sự kiện:
         Lấy sự kiện e ở đầu hàng đợi Pool:
         Nếu PageCategoryCounter[e.category] < 2:
             Thêm e vào PageSelected
             Tăng PageCategoryCounter[e.category] lên 1
         Ngược lại:
             Thêm e vào UnselectedPool

     Nếu PageSelected vẫn chưa đủ 5 (do quota quá nghiêm ngặt):
         Nạp các sự kiện có RawScore cao nhất từ UnselectedPool vào cho đủ 5

     Gộp PageSelected vào FinalRecs
     Cập nhật lại Pool = UnselectedPool

4. Trả về FinalRecs (Gồm 5 sự kiện Trang 1 và 5 sự kiện Trang 2)
```

#### Phân bổ trải nghiệm người dùng ("Không gợi ý trang này thì trang khác"):
* **Trang 1 (Slots 1–5):** Tập trung vào Ý định phiên gần nhất + Thể loại cốt lõi lâu năm + Ưu tiên cùng thành phố. Tối đa 2 sự kiện công nghệ, 2 sự kiện ẩm thực/lãnh đạo, 1 sự kiện nghệ thuật.
* **Trang 2 (Slots 6–10):** Tập trung vào Khám phá (*Exploration / Serendipity*) và các sở thích phụ. Chứa các buổi hòa nhạc âm nhạc đỉnh cao, hội nghị khởi nghiệp, sự kiện thể thao. Người dùng chuyển sang Trang 2 sẽ được tiếp cận một bức tranh hoàn toàn mới mẻ, phong phú!

### 6.3. Chuẩn hóa Điểm số Hiển thị trên Giao diện
Để tỷ lệ phần trăm hiển thị trên nhãn Card `AI Match %` luôn tự nhiên, không bị vượt ngưỡng 100%, điểm thô được chuẩn hóa ánh xạ phi tuyến tính về khoảng $[0.55 - 0.98]$:
$$\text{DisplayScore}(e) = \text{round}\left( \min\left(0.98, \max\left(0.55, \frac{\text{RawScore}(e)}{1.25}\right)\right), 4 \right)$$
Nhãn trên giao diện: `AI 75%` đến `AI 98%`.

---

## 7. CƠ CHẾ SMART DIFF-CHECK KHI CẬP NHẬT HỒ SƠ

Để bảo vệ server AI khỏi tình trạng quá tải do các cập nhật không mang giá trị ngữ nghĩa, tầng Service của Spring Boot (`UserService.java`) cài đặt giải thuật kiểm tra sai khác (*Diff-Check*):

```java
boolean cityChanged = !Objects.equals(cityToUpdate, existingUser.getCity());
boolean categoriesChanged = !Objects.equals(categoriesToUpdate, existingUser.getPreferredCategories());
boolean demographicsChanged = !Objects.equals(genderToUpdate, existingUser.getGender())
        || !Objects.equals(request.dateOfBirth(), existingUser.getDateOfBirth());

if (cityChanged || categoriesChanged || demographicsChanged) {
    aiOutbox.logUserOutbox(userId, "UPDATE_USER");
}
```
* **No-op đối với AI:** Nếu người dùng chỉ sửa Họ tên, Số điện thoại hoặc Email, hệ thống không ghi log outbox, giữ nguyên 100% Vector Profile trong ChromaDB.
* **Kích hoạt tức thì:** Chỉ khi thay đổi Thành phố sinh sống hoặc Thể loại yêu thích hoặc Năm sinh, lệnh outbox mới được gửi để AI tính toán lại Profile Vector.

---

## 8. HỆ THỐNG LƯU VẾT & CHỈ SỐ ĐÁNH GIÁ (EVALUATION METRICS)

Hệ thống lưu vết trọn vẹn vòng đời của từng phiên hiển thị trong bảng `ai_recommendation_logs`:

| Trường | Kiểu dữ liệu | Ý nghĩa |
| :--- | :--- | :--- |
| `id` | `BIGSERIAL` | Khóa chính, mã phiên đề xuất (`rec_log_id`). |
| `users_id` | `INT` | ID của khách hàng nhận gợi ý. |
| `recommended_ids` | `INT[]` | Mảng danh sách các Event ID đã gợi ý theo đúng thứ tự xếp hạng (Top 10). |
| `clicked_event_id` | `INT` | ID của sự kiện mà khách hàng bấm vào xem từ card. |
| `hit_rank` | `INT` | Vị trí thứ mấy trong danh sách mà khách hàng đã click ($1 \dots 10$). |
| `is_booked` | `BOOLEAN` | Đánh dấu `true` nếu khách hàng tiến hành mua vé thành công từ gợi ý đó. |

### Các chỉ số đánh giá độ chính xác của AI:
1. **Mean Reciprocal Rank (MRR):** Đánh giá xem sự kiện khách muốn nằm ở vị trí cao đến mức nào:
   $$\text{MRR} = \frac{1}{|Q|} \sum_{i=1}^{|Q|} \frac{1}{\text{hit\_rank}_i}$$
2. **Hit Rate at K (HR@K):** Tỷ lệ phần trăm phiên gợi ý mà khách có tương tác với ít nhất 1 sự kiện trong Top K:
   $$\text{HR@K} = \frac{\sum_{i=1}^{|Q|} \mathbb{I}(\text{hit\_rank}_i \le K)}{|Q|}$$
3. **Conversion Rate (CVR):** Tỷ lệ chuyển đổi từ việc nhìn thấy card gợi ý đến hành vi thanh toán vé thành công (`is_booked = true`).

---

## 9. KẾT LUẬN & HƯỚNG PHÁT TRIỂN

Phiên bản 1.0 của **EventHub AI Recommendation Engine** đã giải quyết trọn vẹn và khoa học các bài toán thực tế đặt ra:
* Khắc phục hoàn toàn tình trạng "Vector cứng" nhờ cơ chế Đa sở thích (Multi-Interest Max-Pooling) và Thúc đẩy ý định phiên gần nhất.
* Đem lại trải nghiệm lướt xem phong phú qua thuật toán Đa dạng hóa đề xuất và Phân trang 2 trang.
* Tối ưu hóa hiệu năng tính toán thông qua cơ chế Outbox bất đồng bộ và kiểm tra sai khác thông minh.

**Hướng phát triển phiên bản tiếp theo:**
* Nâng cấp mô hình Embedding sang các mô hình lớn hơn như `BAAI/bge-m3` hỗ trợ vector lai (*Sparse + Dense Embedding*).
* Tích hợp mô hình mạng nơ-ron tuần hoàn (GRU4Rec hoặc SASRec) để nắm bắt chuỗi hành trình nhấp chuột trực tiếp theo thời gian thực (*Streaming Real-Time Next-Item Prediction*).
