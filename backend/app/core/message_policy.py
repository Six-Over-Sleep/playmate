"""익명 쪽지 정책 값. 프론트와 같은 shared/messagePolicy.json을 읽는다(#213)."""
import json
from pathlib import Path

CONTRACT = json.loads(
    (Path(__file__).resolve().parents[3] / "shared" / "messagePolicy.json").read_text(encoding="utf-8")
)
BODY_MAX_LENGTH = CONTRACT["bodyMaxLength"]
CONVERSATION_PAGE_SIZE = CONTRACT["conversationPageSize"]
MESSAGE_PAGE_SIZE = CONTRACT["messagePageSize"]
NEW_MESSAGES_LIMIT = CONTRACT["newMessagesLimit"]
PREVIEW_LENGTH = CONTRACT["previewLength"]
UNREAD_COUNT_CAP = CONTRACT["unreadCountCap"]
# 모든 메시지(최초 발송 + 답장)에 적용
SEND_LIMIT_PER_HOUR = CONTRACT["sendLimits"]["perHour"]
SEND_LIMIT_PER_DAY = CONTRACT["sendLimits"]["perDay"]
# 새 대화방을 여는 발송(게시글·댓글의 '쪽지' 버튼으로 처음 보내는 경우)에만 적용
NEW_CONVERSATIONS_PER_HOUR = CONTRACT["sendLimits"]["newConversationsPerHour"]
NEW_CONVERSATIONS_PER_DAY = CONTRACT["sendLimits"]["newConversationsPerDay"]
# 한 대화방에서 상대의 답장 없이 연속으로 보낼 수 있는 수
UNANSWERED_PER_CONVERSATION = CONTRACT["sendLimits"]["unansweredPerConversation"]
