# DTO (Data Transfer Object): dữ liệu đi qua ranh giới của AI service.
#   recommend_dto.py : API gợi ý, tìm kiếm, nhận log (EventItem, FeedResponse, SearchResponse...)
#   chat_dto.py      : API chatbot (ChatResponse, MessageItem, ChatQuota...) và câu trả lời
#                      của Gemini (SqlAnswer)
#   log_dto.py       : log hành vi user gửi từ API sang worker (ActionLog, ShowLog)
#   assistant_dto.py : API trợ lý AI cho khách hàng / nhân viên / admin
# Bảng DB nằm ở thư mục models/.
