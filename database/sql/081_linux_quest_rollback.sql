-- 081_linux_quest.sql 되돌리기 (검토 후 수동 실행)
-- 지급된 XP 이력(member_xp_history)과 회원 업적 기록은 감사 추적을 위해 삭제하지 않는다.
-- 기존 경기 기록(game_matches 등)이 참조하므로 games 행은 삭제하지 않고 ARCHIVED로만 바꾼다.
BEGIN;

-- 구 079 로컬 적용본에만 있던 테이블(081에서 제거)도 함께 정리한다.
DROP TABLE IF EXISTS public.linux_quest_stage_records;
DROP TABLE IF EXISTS public.linux_quest_runs;

UPDATE public.games SET status = 'ARCHIVED', updated_at = NOW() WHERE slug = 'linux-quest';

DELETE FROM public.achievement_definitions AS d
WHERE d.achievement_code LIKE 'LQ\_%'
  AND NOT EXISTS (SELECT 1 FROM public.member_achievements AS m WHERE m.achievement_id = d.achievement_id);

DELETE FROM xp_award_policies WHERE activity_type IN ('LINUX_QUEST_EASY', 'LINUX_QUEST_NORMAL', 'LINUX_QUEST_HARD');
DELETE FROM xp_limit_policies WHERE limit_key = 'LINUX_QUEST_DAILY_XP';

COMMIT;
