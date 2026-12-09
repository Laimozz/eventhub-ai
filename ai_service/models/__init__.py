# LỚP THỰC THỂ (entity): dữ liệu nghiệp vụ, do repository / kho vector / Gemini đọc ra rồi đóng gói.
#   event_model.py : EventItem (1 sự kiện để hiển thị), EventMatch (1 sự kiện kèm điểm), FeedSession
#   score_model.py : UserEventScore, SessionData, UserScoreData (điểm yêu thích)
#   log_model.py   : ActionLog, ShowLog (log hành vi user)
#   chat_model.py  : ChatQuota, ConversationItem, MessageItem, SavedAnswer, SqlAnswer, SqlResult
# Khuôn dữ liệu vào/ra của API (DTO) nằm riêng ở thư mục dto/.
