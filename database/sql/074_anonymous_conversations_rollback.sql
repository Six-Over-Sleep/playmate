-- PLAYMATE 074 롤백: 대화방 구조만 되돌린다(#213).
--
-- - 쪽지(anonymous_messages)는 한 건도 지우지 않는다. conversation_id 컬럼만 제거한다.
--   074 이후 대화방에서 보낸 답장은 대화방의 원문(source_*) 값을 그대로 가진 쪽지로 남는다.
-- - member_blocks(회원 쌍 차단)는 그대로 둔다. 대화방별 차단 기록 표만 제거한다.
-- - 073의 받은 쪽지함·미읽음 인덱스를 다시 만든다(073 코드로 돌아갈 때 필요).
-- 실행 전 백업: pg_dump -t public.anonymous_conversations -t public.anonymous_conversation_blocks

BEGIN;
SET LOCAL lock_timeout = '10s';

CREATE INDEX IF NOT EXISTS idx_anonymous_messages_receiver_visible
    ON public.anonymous_messages (receiver_member_id, message_id DESC)
    WHERE NOT hidden_for_receiver;
CREATE INDEX IF NOT EXISTS idx_anonymous_messages_receiver_unread_visible
    ON public.anonymous_messages (receiver_member_id)
    WHERE read_at IS NULL AND NOT hidden_for_receiver;

DROP INDEX IF EXISTS public.idx_anonymous_messages_conversation;
DROP INDEX IF EXISTS public.idx_anonymous_messages_unread_by_conversation;

DROP TABLE IF EXISTS public.anonymous_conversation_blocks;
ALTER TABLE public.anonymous_messages DROP COLUMN IF EXISTS conversation_id;
DROP TABLE IF EXISTS public.anonymous_conversations;

COMMIT;
