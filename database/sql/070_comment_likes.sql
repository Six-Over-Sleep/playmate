-- PostgreSQL 18
-- 070: 게시판 댓글 좋아요 (#215)
--
-- 회원은 게시판 댓글 하나에 좋아요를 한 번만 누를 수 있다(기본키로 중복 방지).
-- 본인 댓글 좋아요 금지와 게시판 댓글 한정(모임·취업 제외)은 서비스에서 검사한다.
-- 댓글은 논리 삭제되므로 행이 남지만, 혹시 댓글 행을 지우면 좋아요도 함께 지운다.
--
-- 백엔드 배포 전에 적용해야 한다(댓글 조회가 comment_likes를 사용한다).
-- 여러 번 실행해도 결과가 같다.

BEGIN;

CREATE TABLE IF NOT EXISTS public.comment_likes (
    comment_id BIGINT NOT NULL REFERENCES public.comments(comment_id) ON DELETE CASCADE,
    member_id BIGINT NOT NULL REFERENCES public.members(member_id),
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT pk_comment_likes PRIMARY KEY (comment_id, member_id)
);

COMMENT ON TABLE public.comment_likes IS '게시판 댓글 좋아요(회원당 댓글 1회)';

-- 회원별 좋아요 목록·회원 탈퇴 정리
CREATE INDEX IF NOT EXISTS idx_comment_likes_member
    ON public.comment_likes (member_id, created_at DESC);

COMMIT;

-- 확인
-- SELECT to_regclass('public.comment_likes');
