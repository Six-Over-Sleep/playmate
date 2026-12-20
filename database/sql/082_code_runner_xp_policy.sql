-- 082 CODE RUNNER (파이썬 미로 탈출 게임, 이슈 #292) XP 정책 — PostgreSQL 18
--
-- 새 테이블 없음. 기존 XP 구조를 그대로 쓴다.
--   xp_award_policies : 난이도별 최초 클리어 지급량 3행 (이 파일이 추가하는 유일한 데이터)
--   member_xp_history : 클리어 기록. event_key = 'CODE_RUNNER:<난이도>' 와 UNIQUE(member_id, event_key)로 중복 지급 차단
--   member_levels     : 종합 XP·레벨
-- 문제·맵·구간은 shared/codeRunnerBank.json 에 있고 DB에 저장하지 않는다.
-- 난이도 키(BEGINNER/INTERMEDIATE/ADVANCED)는 shared/codeRunnerBank.json 의 levels 키와 같아야 한다.
-- 기존 정책 값은 바꾸지 않는다(ON CONFLICT DO NOTHING). 값은 팀 검토 후 조정 가능.
--
-- 적용: 000~081 적용 후 한 트랜잭션으로 실행한다. 되돌리기: 082_code_runner_xp_policy_rollback.sql

BEGIN;

DO $pre$
BEGIN
    IF to_regclass('public.xp_award_policies') IS NULL OR to_regclass('public.member_xp_history') IS NULL THEN
        RAISE EXCEPTION 'XP tables missing: apply 023, 027 first';
    END IF;
END
$pre$;

INSERT INTO xp_award_policies (activity_type, xp_amount)
VALUES
    ('CODE_RUNNER_BEGINNER', 5),
    ('CODE_RUNNER_INTERMEDIATE', 5),
    ('CODE_RUNNER_ADVANCED', 10)
ON CONFLICT (activity_type) DO NOTHING;

DO $verify$
BEGIN
    IF (SELECT COUNT(*) FROM xp_award_policies
        WHERE activity_type IN ('CODE_RUNNER_BEGINNER', 'CODE_RUNNER_INTERMEDIATE', 'CODE_RUNNER_ADVANCED')
          AND xp_amount > 0) <> 3 THEN
        RAISE EXCEPTION 'code-runner XP policies missing or not positive';
    END IF;
END
$verify$;

COMMIT;
