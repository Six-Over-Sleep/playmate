-- PlayMate 071 롤백: 익명 쪽지 테이블 제거 (#213)
-- 주의: 저장된 쪽지가 모두 삭제된다. 운영 DB에서는 반드시 백업(pg_dump -t public.anonymous_messages) 후
-- 담당자 확인을 거쳐 실행한다. 다른 테이블은 변경하지 않는다.
BEGIN;
DROP TABLE IF EXISTS public.anonymous_messages;
COMMIT;
