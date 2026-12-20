-- 082_code_runner_xp_policy.sql 되돌리기 (검토 후 수동 실행)
-- 지급된 XP 이력(member_xp_history)은 감사 추적을 위해 삭제하지 않는다.
-- 정책 행이 없으면 API는 클리어를 인정하되 XP 지급을 '미지원'으로 응답한다.
BEGIN;

DELETE FROM xp_award_policies
WHERE activity_type IN ('CODE_RUNNER_BEGINNER', 'CODE_RUNNER_INTERMEDIATE', 'CODE_RUNNER_ADVANCED');

COMMIT;
