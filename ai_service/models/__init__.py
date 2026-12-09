# MODELS: mỗi lớp ứng với 1 bảng trong DB mà AI service đọc / ghi.
#   user_score_model.py : UserEventScore (user_event_scores), UserScoreState (user_score_states)
#   ai_chat_model.py  : AiConversation (ai_conversations), AiMessage (ai_messages)
# Dữ liệu đi ra ngoài (API, Gemini, file log) nằm ở thư mục dto/.
