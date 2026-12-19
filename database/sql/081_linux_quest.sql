-- 081 LINUX QUEST (GameZone 리눅스 터미널 학습 게임) — PostgreSQL 18
--
-- 번호: develop에 079(익명 쪽지 DM 알림)·080(코딩 배틀)이 먼저 들어와 081로 정했다.
--       이 파일은 develop에 커밋된 적이 없으므로 기존 적용 이력과 충돌하지 않는다.
-- 적용 전제: 000~080, 특히 GameZone 최종 7테이블 구조(054~068: games.supported_modes,
-- game_match_players.score/duration_ms/finalized_at)와 XP(023·025·027), 업적(035).
-- 기존 테이블·컬럼·제약·정책 값은 변경하지 않는다. (신규 행 + 게임 전용 테이블 1개만 추가)
-- 080의 "game_* 테이블 7개" 검증에 영향을 주지 않도록 신규 테이블은 game_ 접두사를 쓰지 않는다.
--
-- 재사용하는 기존 구조
--   games               : 'linux-quest' 게임 1행 (SOLO)
--   game_matches        : 공식 플레이 1회 = 1경기 (스토리 1스테이지 또는 타임어택 1세트)
--   game_match_players  : 플레이어·당시 기수 스냅샷·확정 점수(score/duration_ms/finalized_at)
--   game_attempts       : 명령어/힌트/재시작 입력 로그(request_id 중복 방지). 서버가 이 로그를 초기 상태부터
--                         재실행해 결과를 확정한다. judge_status/accepted_seq(080)는 쓰지 않는다(NULL).
--   member_xp_history / member_levels / xp_award_policies / xp_limit_policies : XP 지급(최초 클리어 1회)
--   achievement_definitions / member_achievements : 게임 업적
--
-- 신규 테이블(게임 고유 메타데이터) — 1개
--   linux_quest_runs : 경기별 모드·난이도·스테이지·제한시간·진행/확정 요약(클리어 수·힌트·명령 수·결과 스냅샷)
--   (회원별 스테이지 최고 기록은 별도 테이블 없이 CLEARED 경기에서 집계한다.)
--
-- 적용: DBeaver 등에서 전체 스크립트를 한 트랜잭션으로 실행한다. 운영 반영은 팀 검토 후 진행한다.
-- 되돌리기: 081_linux_quest_rollback.sql

BEGIN;

DO $pre$
BEGIN
    IF to_regclass('public.games') IS NULL
       OR to_regclass('public.game_matches') IS NULL
       OR to_regclass('public.game_match_players') IS NULL
       OR to_regclass('public.game_attempts') IS NULL THEN
        RAISE EXCEPTION 'GameZone tables missing: apply 033 and 054-068 first';
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM information_schema.columns
        WHERE table_schema = 'public' AND table_name = 'games' AND column_name = 'supported_modes'
    ) OR NOT EXISTS (
        SELECT 1 FROM information_schema.columns
        WHERE table_schema = 'public' AND table_name = 'game_match_players' AND column_name = 'finalized_at'
    ) THEN
        RAISE EXCEPTION 'GameZone consolidated columns missing: apply 054-068 first';
    END IF;
    IF to_regclass('public.linux_quest_stage_records') IS NOT NULL THEN
        -- 구 079 로컬 적용본에만 있던 테이블. 081은 사용하지 않으며 데이터 보존을 위해 자동 삭제하지 않는다.
        RAISE NOTICE 'linux_quest_stage_records(구 079 로컬 적용본)는 더 이상 사용하지 않습니다. 필요 시 수동 삭제';
    END IF;
    IF to_regclass('public.xp_award_policies') IS NULL OR to_regclass('public.xp_limit_policies') IS NULL
       OR to_regclass('public.achievement_definitions') IS NULL THEN
        RAISE EXCEPTION 'XP/achievement tables missing: apply 023, 027, 035 first';
    END IF;
END
$pre$;

-- 1. 게임 카탈로그 (category_name/category_sort_order는 062 트리거가 채운다)
INSERT INTO public.games (slug, title, description, category_code, game_type, status, rules, supported_modes)
VALUES (
    'linux-quest', 'LINUX QUEST',
    '가상 리눅스 터미널에서 명령어를 입력해 미션을 해결하는 개발자 성장 시뮬레이션',
    'GENERAL', 'MINI', 'PUBLISHED',
    '{"modes": ["STORY", "TIME_ATTACK", "PRACTICE"], "difficulties": ["EASY", "NORMAL", "HARD"],
      "stages_per_difficulty": 10, "engine": "virtual-shell", "official_scoring": "server-replay"}'::jsonb,
    ARRAY['SOLO']::text[]
)
ON CONFLICT (slug) DO NOTHING;

-- 2. 경기별 메타데이터·확정 결과
CREATE TABLE IF NOT EXISTS public.linux_quest_runs (
    match_id BIGINT PRIMARY KEY REFERENCES public.game_matches(match_id) ON DELETE CASCADE,
    member_id BIGINT NOT NULL REFERENCES public.members(member_id) ON DELETE CASCADE,
    play_mode VARCHAR(12) NOT NULL CHECK (play_mode IN ('STORY', 'TIME_ATTACK')),
    difficulty VARCHAR(8) NOT NULL CHECK (difficulty IN ('EASY', 'NORMAL', 'HARD')),
    stage_id VARCHAR(20) CHECK (stage_id IS NULL OR stage_id ~ '^(easy|normal|hard)-[0-9]{2}$'),
    run_status VARCHAR(12) NOT NULL DEFAULT 'RUNNING'
        CHECK (run_status IN ('RUNNING', 'CLEARED', 'FINISHED', 'EXPIRED', 'ABANDONED')),
    deadline_at TIMESTAMPTZ,
    cleared_count SMALLINT NOT NULL DEFAULT 0 CHECK (cleared_count BETWEEN 0 AND 10),
    score INTEGER NOT NULL DEFAULT 0 CHECK (score >= 0),
    hints_used SMALLINT NOT NULL DEFAULT 0 CHECK (hints_used >= 0),
    command_count INTEGER NOT NULL DEFAULT 0 CHECK (command_count >= 0),
    duration_ms BIGINT CHECK (duration_ms IS NULL OR duration_ms >= 0),
    xp_awarded INTEGER NOT NULL DEFAULT 0 CHECK (xp_awarded >= 0),
    result JSONB NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(result) = 'object'),
    created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    finished_at TIMESTAMPTZ,
    CONSTRAINT chk_linux_quest_runs_mode CHECK (
        (play_mode = 'STORY' AND stage_id IS NOT NULL AND deadline_at IS NULL)
        OR (play_mode = 'TIME_ATTACK' AND stage_id IS NULL AND deadline_at IS NOT NULL)
    ),
    CONSTRAINT chk_linux_quest_runs_finished CHECK (
        (run_status = 'RUNNING') = (finished_at IS NULL)
    ),
    CONSTRAINT chk_linux_quest_runs_result_size CHECK (octet_length(result::text) <= 65536)
);

-- 회원당 진행 중 공식 세션 1개(새 세션 시작 시 이전 세션은 ABANDONED 처리)
CREATE UNIQUE INDEX IF NOT EXISTS uq_linux_quest_runs_one_running
    ON public.linux_quest_runs (member_id) WHERE run_status = 'RUNNING';
CREATE INDEX IF NOT EXISTS idx_linux_quest_runs_time_attack_rank
    ON public.linux_quest_runs (difficulty, cleared_count DESC, score DESC, duration_ms ASC)
    WHERE play_mode = 'TIME_ATTACK' AND run_status IN ('FINISHED', 'EXPIRED');
CREATE INDEX IF NOT EXISTS idx_linux_quest_runs_member_recent
    ON public.linux_quest_runs (member_id, created_at DESC);

-- 3. 회원별 스테이지 기록 집계용 인덱스 (별도 기록 테이블 대신 CLEARED 경기에서 집계)
CREATE INDEX IF NOT EXISTS idx_linux_quest_runs_member_stage_cleared
    ON public.linux_quest_runs (member_id, stage_id)
    WHERE play_mode = 'STORY' AND run_status = 'CLEARED';

-- 4. XP 정책 (신규 행만 추가, 기존 값 유지). 값은 팀 검토 후 조정 가능
INSERT INTO xp_award_policies (activity_type, xp_amount)
VALUES
    ('LINUX_QUEST_EASY', 10),
    ('LINUX_QUEST_NORMAL', 20),
    ('LINUX_QUEST_HARD', 30)
ON CONFLICT (activity_type) DO NOTHING;

INSERT INTO xp_limit_policies (limit_key, limit_value)
VALUES
    ('LINUX_QUEST_DAILY_XP', 150)
ON CONFLICT (limit_key) DO NOTHING;

-- 5. 업적
INSERT INTO public.achievement_definitions
    (achievement_code, achievement_name, description, category, rarity, icon_key, award_rule)
VALUES
    ('LQ_FIRST_COMMAND', 'First Command', 'LINUX QUEST에서 첫 명령어 실행', 'SKILL', 'COMMON', 'linux-quest-terminal', '{"game": "linux-quest", "rule": "first_command"}'),
    ('LQ_HELLO_LINUX', 'Hello Linux', '첫 미션 완료', 'SKILL', 'COMMON', 'linux-quest-hello', '{"game": "linux-quest", "rule": "first_clear"}'),
    ('LQ_FILE_MASTER', 'File Master', '파일 관리 종합 미션(easy-10) 완료', 'SKILL', 'RARE', 'linux-quest-file', '{"game": "linux-quest", "stages": ["easy-10"]}'),
    ('LQ_PERMISSION_MASTER', 'Permission Master', '권한 미션(normal-03 또는 hard-07) 완료', 'SKILL', 'RARE', 'linux-quest-permission', '{"game": "linux-quest", "any_stage": ["normal-03", "hard-07"]}'),
    ('LQ_LOG_DETECTIVE', 'Log Detective', '로그 분석 미션(normal-06 또는 hard-02) 완료', 'SKILL', 'RARE', 'linux-quest-log', '{"game": "linux-quest", "any_stage": ["normal-06", "hard-02"]}'),
    ('LQ_PROCESS_MANAGER', 'Process Manager', '프로세스 미션(normal-09 또는 hard-04) 완료', 'SKILL', 'RARE', 'linux-quest-process', '{"game": "linux-quest", "any_stage": ["normal-09", "hard-04"]}'),
    ('LQ_LINUX_ENGINEER', 'Linux Engineer', 'NORMAL 10개 스테이지 전체 완료', 'SKILL', 'EPIC', 'linux-quest-normal', '{"game": "linux-quest", "difficulty": "NORMAL"}'),
    ('LQ_DEVOPS_MASTER', 'DevOps Master', 'HARD 10개 스테이지 전체 완료', 'SKILL', 'EPIC', 'linux-quest-hard', '{"game": "linux-quest", "difficulty": "HARD"}'),
    ('LQ_TERMINAL_LEGEND', 'Terminal Legend', '전체 30개 스테이지 완료', 'SKILL', 'LEGENDARY', 'linux-quest-legend', '{"game": "linux-quest", "all": 30}')
ON CONFLICT (achievement_code) DO NOTHING;

DO $verify$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM public.games WHERE slug = 'linux-quest' AND 'SOLO' = ANY (supported_modes)) THEN
        RAISE EXCEPTION 'linux-quest game row missing';
    END IF;
    IF (SELECT COUNT(*) FROM xp_award_policies WHERE activity_type LIKE 'LINUX\_QUEST\_%') <> 3 THEN
        RAISE EXCEPTION 'linux-quest XP policies missing';
    END IF;
    IF (SELECT COUNT(*) FROM public.achievement_definitions WHERE achievement_code LIKE 'LQ\_%') <> 9 THEN
        RAISE EXCEPTION 'linux-quest achievements missing';
    END IF;
END
$verify$;

COMMIT;
