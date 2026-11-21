Model tìm kiếm: `intfloat/multilingual-e5-small`, model gợi ý liên quan: `sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2`, 42 câu tìm kiếm, 62 sự kiện

| Cách tìm | Recall@5 | MRR@10 | nDCG@10 |
|---|---|---|---|
| Chỉ từ khóa (PostgreSQL full-text) | 0.879 | 0.893 | 0.889 |
| Chỉ vector (embedding) | 0.976 | 0.976 | 0.97 |
| Lai RRF trọng số 1:1 | 0.97 | 0.945 | 0.948 |
| Lai RRF có trọng số 3:1 (đang dùng trong /search) | 0.976 | 0.964 | 0.963 |

Gợi ý liên quan (Precision@5 theo thể loại: trong 5 sự kiện giống nhất có bao nhiêu % cùng thể loại):
- vector gốc (đang dùng): 81.0%
- vector đã trừ trung bình (chỉ để so sánh): 79.0%
Thời gian mã hóa 1 câu tìm kiếm (trung vị): 22.8 ms
