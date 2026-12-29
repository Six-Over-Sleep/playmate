BEGIN;

SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '30s';

-- 기존 타자 게임 카탈로그 검증
DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1
        FROM public.games
        WHERE slug = 'typing-race'
          AND 'SOLO' = ANY(supported_modes)
    ) THEN
        RAISE EXCEPTION 'Typing game catalog is invalid';
    END IF;
END $$;

-- 미로찾기 카탈로그 등록
INSERT INTO public.games (
    slug,
    title,
    description,
    category_code,
    category_name,
    category_sort_order,
    game_type,
    status,
    rules,
    supported_modes
)
VALUES (
    'maze',
    '미로찾기',
    'Python 코드를 활용한 미로 탈출 게임',
    'PYTHON',
    'Python',
    10,
    'MINI',
    'DRAFT',
    '{"record_schema":"solo-v1"}'::jsonb,
    ARRAY['SOLO']::text[]
)
ON CONFLICT (slug) DO NOTHING;

-- 동일한 시작 요청의 중복 경기 생성 방지
CREATE UNIQUE INDEX IF NOT EXISTS
    uq_gamezone_solo_start_request_087
ON public.game_matches (
    game_id,
    host_member_id,
    (rules_snapshot->>'start_request_id')
)
WHERE rules_snapshot->>'record_schema' = 'solo-v1';

-- 게임별 진행 중인 경기 중복 생성 방지
CREATE UNIQUE INDEX IF NOT EXISTS
    uq_gamezone_solo_running_087
ON public.game_matches (
    game_id,
    host_member_id
)
WHERE status = 'RUNNING'
  AND rules_snapshot->>'record_schema' = 'solo-v1';

COMMIT;
