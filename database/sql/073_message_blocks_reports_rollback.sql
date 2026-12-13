-- PLAYMATE 073 롤백: 차단·신고 추가분만 되돌린다(072 쪽지 데이터와 034 member_blocks 차단 행은 유지).
--
-- 주의(백업 후 실행):
-- - content_reports(댓글·쪽지 신고와 증거 스냅샷)가 모두 삭제된다.
-- - hidden_for_receiver 컬럼이 사라지면 차단 중에 보낸 쪽지가 수신자 받은 쪽지함에 보이게 된다.
--   보이지 않게 하려면 롤백 전에 아래 주석의 DELETE를 먼저 실행한다.
-- - 게시글 신고 사유 SEXUAL·INAPPROPRIATE는 이전 제약에 없으므로 OTHER로 바꾼 뒤 제약을 되돌린다.
-- - member_blocks는 034 소유 테이블이므로 지우지 않고 073에서 추가한 컬럼만 제거한다.
BEGIN;
SET LOCAL lock_timeout = '10s';
SET LOCAL search_path = public, pg_catalog;

-- DELETE FROM anonymous_messages WHERE hidden_for_receiver;

DROP TABLE IF EXISTS public.content_reports;

UPDATE public.post_reactions SET reason = 'OTHER'
WHERE reaction_type = 'REPORT' AND reason IN ('SEXUAL', 'INAPPROPRIATE');
ALTER TABLE public.post_reactions DROP CONSTRAINT IF EXISTS post_reactions_reason_check;
ALTER TABLE public.post_reactions ADD CONSTRAINT post_reactions_reason_check
    CHECK (reason IN ('SPAM', 'ABUSE', 'HATE', 'PRIVACY', 'OTHER'));

CREATE INDEX IF NOT EXISTS idx_anonymous_messages_receiver_latest
    ON public.anonymous_messages(receiver_member_id, message_id DESC);
CREATE INDEX IF NOT EXISTS idx_anonymous_messages_receiver_unread
    ON public.anonymous_messages(receiver_member_id)
    WHERE read_at IS NULL;
DROP INDEX IF EXISTS public.idx_anonymous_messages_receiver_visible;
DROP INDEX IF EXISTS public.idx_anonymous_messages_receiver_unread_visible;
ALTER TABLE public.anonymous_messages DROP COLUMN IF EXISTS hidden_for_receiver;

DROP INDEX IF EXISTS public.uq_member_blocks_block_id;
ALTER TABLE public.member_blocks DROP COLUMN IF EXISTS source_message_id;
ALTER TABLE public.member_blocks DROP COLUMN IF EXISTS block_id;

COMMIT;
