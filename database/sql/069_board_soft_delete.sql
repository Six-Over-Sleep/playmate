-- PostgreSQL 18
-- 069: 관리자 게시판 삭제(논리 삭제) (#212)
--
-- 관리자가 회원이 만든 게시판을 삭제하면 boards.deleted_at·deleted_by를 기록하고,
-- 그 게시판의 게시글도 posts.deleted_at으로 함께 숨긴다. 데이터는 지우지 않으므로 복구할 수 있다.
-- 삭제된 게시판 이름은 다시 쓸 수 있도록, 이름 중복 검사를 삭제되지 않은 게시판으로 한정한다.
--
-- 백엔드 배포 전에 적용해야 한다(게시판 조회가 deleted_at 컬럼을 사용한다).
-- 여러 번 실행해도 결과가 같다.

BEGIN;

ALTER TABLE public.boards
    ADD COLUMN IF NOT EXISTS deleted_at TIMESTAMP,
    ADD COLUMN IF NOT EXISTS deleted_by BIGINT REFERENCES public.members(member_id);

COMMENT ON COLUMN public.boards.deleted_at IS '관리자가 게시판을 삭제한 시각(논리 삭제). NULL이면 사용 중';
COMMENT ON COLUMN public.boards.deleted_by IS '게시판을 삭제한 관리자 회원 ID';

-- 001의 전체 이름 유일 인덱스를 사용 중인 게시판 전용 부분 인덱스로 바꾼다.
CREATE UNIQUE INDEX IF NOT EXISTS uq_boards_name_ci_active
    ON public.boards (LOWER(board_name))
    WHERE deleted_at IS NULL;
DROP INDEX IF EXISTS public.uq_boards_name_ci;

COMMIT;

-- 확인
-- SELECT column_name FROM information_schema.columns
--  WHERE table_schema = 'public' AND table_name = 'boards' AND column_name IN ('deleted_at', 'deleted_by');
-- SELECT indexname FROM pg_indexes WHERE tablename = 'boards' AND indexname LIKE 'uq_boards_name_ci%';
