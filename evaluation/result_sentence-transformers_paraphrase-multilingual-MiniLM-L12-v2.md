Model: `sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2`, 42 câu tìm kiếm, 62 sự kiện

| Cách tìm | Recall@5 | MRR@10 | nDCG@10 |
|---|---|---|---|
| Chỉ từ khóa (PostgreSQL full-text) | 0.879 | 0.893 | 0.889 |
| Chỉ vector (embedding) | 0.94 | 0.862 | 0.887 |
| Lai RRF trọng số 1:1 | 0.923 | 0.935 | 0.939 |
| Lai RRF có trọng số 3:1 (đang dùng trong /search) | 0.946 | 0.91 | 0.914 |

Gợi ý liên quan theo vector: 81.0% trong 5 sự kiện giống nhất có cùng thể loại (Precision@5 theo thể loại)
Thời gian mã hóa 1 câu tìm kiếm (trung vị): 25.0 ms
