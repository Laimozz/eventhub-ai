# DTO (Data Transfer Object): dữ liệu đi qua ranh giới của AI service.
#   recommendation_dto.py : API gợi ý, tìm kiếm, nhận log (EventItem, FeedResponse, SearchResponse...)
#   organizer_chat_dto.py      : API chatbot (ChatResponse, MessageItem, ChatQuota...) và câu trả lời
#                      của Gemini (SqlAnswer)
#   interaction_log_dto.py       : log hành vi user gửi từ API sang worker (ActionLog, ShowLog)
#   assistant_dto.py : API trợ lý AI cho khách hàng / nhân viên / admin
# Bảng DB nằm ở thư mục models/.
