# Code Shuffle 배포 가이드

Code Shuffle(`python-block`, 이슈 #295)을 운영에 배포하고, 문제가 생겼을 때 멈추고 되돌리는 절차입니다. 공통 배포 구조는 [운영 배포 가이드](operations/02_DEPLOYMENT_GUIDE.md), 문제 추가와 수정은 [문제은행 관리 안내](CODE_SHUFFLE_PROBLEM_BANK.md)를 참고하세요.

## 요약

1. `main`에 병합하기 **전에** 082를 운영 DB에 적용합니다. `main`에 병합하면 Backend와 Frontend가 자동으로 배포됩니다.
2. 082를 적용한 직후 게임은 `DRAFT`입니다. 코드가 먼저 배포되어도 경기를 시작할 수 없습니다.
3. 기존 기능과 준비 상태를 확인하고 승인을 받은 뒤 `PUBLISHED`로 바꿉니다.
4. 문제가 생기면 `DRAFT`로 되돌립니다. 082 rollback은 서비스를 멈추는 방법이 아닙니다.

새 환경변수, 의존성, 서버, 외부 서비스는 없습니다.

## 1. 배포 전 확인

아래 조회는 모두 읽기 전용입니다. 운영 DB 접속은 담당자가 승인을 받고 진행합니다.

### 1-1. DB 버전

```sql
SHOW server_version;
```

주 버전이 18이어야 합니다. 082는 다른 버전에서 아무것도 바꾸지 않고 멈춥니다. 저장소의 운영 문서에는 PostgreSQL 18로 적혀 있지만, 배포 직전에 다시 확인하세요.

### 1-2. 082 번호

`082`로 시작하는 파일이 두 개입니다.

| 파일 | 내용 |
|---|---|
| `082_maze_xp_policy.sql` | 미로찾기(#292) XP 정책 3행 |
| `082_python_block.sql` | Code Shuffle 표, 트리거, 게임 1행, XP 정책 4행 |

서로 다른 객체만 다루므로 순서와 관계없이 적용할 수 있고, 한쪽을 되돌려도 다른 쪽에 영향이 없습니다. "082 적용 완료"라고만 적으면 어느 파일인지 알 수 없으니 **파일 이름 전체로 기록하세요.** `database/README.md`의 같은 번호 규칙을 따릅니다.

### 1-3. 필요한 표와 제약

082는 필요한 표, 컬럼, 제약을 스스로 검사하고 맞지 않으면 멈춥니다. 다만 다음 항목은 082가 검사하지 않고 Backend가 실행 중에 확인하므로 미리 봅니다.

```sql
-- 비어 있어야 정상
SELECT t AS missing_table
FROM unnest(ARRAY['game_attempts', 'member_levels', 'level_policies', 'member_enrollments', 'cohorts']) AS t
WHERE to_regclass('public.' || t) IS NULL;

-- 두 줄이 모두 있어야 정상: 제출 중복 방지, XP 중복 지급 방지
SELECT conrelid::regclass AS table_name, pg_get_constraintdef(oid) AS definition
FROM pg_constraint
WHERE contype = 'u'
  AND ((conrelid = 'public.game_attempts'::regclass AND pg_get_constraintdef(oid) = 'UNIQUE (member_id, request_id)')
    OR (conrelid = 'public.member_xp_history'::regclass AND pg_get_constraintdef(oid) = 'UNIQUE (member_id, event_key)'));

-- 처음 적용할 때는 세 값이 모두 0이어야 정상
SELECT (SELECT count(*) FROM public.games WHERE slug = 'python-block') AS games,
       (SELECT count(*) FROM public.xp_award_policies WHERE activity_type LIKE 'PYTHON\_BLOCK\_%') AS award_policies,
       (SELECT count(*) FROM public.xp_limit_policies WHERE limit_key = 'PYTHON_BLOCK_DAILY_XP') AS limit_policies;
```

XP 정책은 082가 넣습니다. EASY 10, NORMAL 20, HARD 30 XP이고 하루 한도는 150 XP입니다. 원장의 `event_key`는 `PYTHON_BLOCK:PROBLEM:<문제 ID>`이므로 문제마다 한 번만 지급됩니다.

### 1-4. Backend DB 계정의 권한

이전 배포 기록의 앱 계정은 `playmate_app`입니다. 실제 이름과 표 소유자를 먼저 확인하세요.

```sql
SELECT tablename, tableowner FROM pg_tables
WHERE schemaname = 'public'
  AND tablename IN ('games', 'game_matches', 'game_match_players', 'game_attempts', 'members', 'member_xp_history', 'member_levels');
```

082에는 `GRANT`가 없습니다. 새 표 `python_block_runs`는 082를 실행한 계정이 소유합니다.

- **앱 계정이 기존 게임 표를 소유한다면:** 071 때처럼 `SET ROLE`로 앱 계정이 되어 082를 적용합니다. 추가 권한이 필요 없습니다. 앱 계정에 `public` 스키마의 `CREATE` 권한이 있어야 합니다.
- **소유자가 따로 있다면:** 소유 계정으로 적용한 뒤 아래에서 부족한 권한만 줍니다.

Code Shuffle이 실제로 쓰는 최소 권한입니다. 일회용 DB에서 이 권한만 가진 계정으로 시작, 오답, 정답, XP 지급, 포기, 기록, 랭킹이 모두 동작하는 것을 확인했습니다.

| 표 | SELECT | INSERT | UPDATE할 컬럼 |
|---|:-:|:-:|---|
| `games` | ○ | | `updated_at` (아래 설명) |
| `members`, `member_enrollments` | ○ | | |
| `game_matches` | ○ | ○ | `status`, `finished_at` |
| `game_match_players` | ○ | ○ | `player_status`, `score`, `duration_ms`, `is_valid`, `finalized_at` |
| `game_attempts` | ○ | ○ | |
| `python_block_runs` | ○ | ○ | `run_status`, `finished_at`, `attempts_used`, `remaining_ms_at_clear`, `xp_status`, `xp_awarded` |
| `member_levels` | ○ | ○ | `total_xp`, `level`, `updated_at` |
| `member_xp_history` | ○ | ○ | |
| `level_policies`, `xp_award_policies`, `xp_limit_policies` | ○ | | |

- 경기를 시작할 때 `games` 행을 `FOR SHARE`로 잠급니다. PostgreSQL은 이 잠금에 `SELECT`와, 한 컬럼 이상의 `UPDATE` 권한을 요구합니다. 앱은 `games`를 실제로 수정하지 않으므로 `updated_at` 한 컬럼이면 됩니다. 권한이 없으면 화면은 시작할 수 있다고 나오지만 시작 요청이 오류로 끝납니다.
- `DELETE`, `TRUNCATE`, `GRANT ALL`은 필요 없습니다. 게임 공개 상태는 운영자 계정으로 바꿉니다.
- 다른 기능에 필요한 기존 권한은 회수하지 마세요.

권한이 필요한 항목 가운데 부족한 것만 보여 주는 조회입니다. 082를 적용한 뒤 실행하고, 계정 이름을 바꿔 쓰세요.

```sql
WITH app AS (SELECT 'playmate_app'::name AS role)
SELECT v.tbl, v.priv
FROM app, (VALUES
  ('games', 'SELECT'), ('members', 'SELECT'), ('member_enrollments', 'SELECT'),
  ('game_matches', 'SELECT'), ('game_matches', 'INSERT'),
  ('game_match_players', 'SELECT'), ('game_match_players', 'INSERT'),
  ('game_attempts', 'SELECT'), ('game_attempts', 'INSERT'),
  ('python_block_runs', 'SELECT'), ('python_block_runs', 'INSERT'),
  ('member_levels', 'SELECT'), ('member_levels', 'INSERT'),
  ('member_xp_history', 'SELECT'), ('member_xp_history', 'INSERT'),
  ('level_policies', 'SELECT'), ('xp_award_policies', 'SELECT'), ('xp_limit_policies', 'SELECT')
) AS v(tbl, priv)
WHERE NOT has_table_privilege(app.role, 'public.' || v.tbl, v.priv)
UNION ALL
SELECT u.tbl, 'UPDATE (' || u.col || ')'
FROM app, (VALUES
  ('game_matches', 'status'), ('game_matches', 'finished_at'),
  ('game_match_players', 'player_status'), ('game_match_players', 'score'), ('game_match_players', 'duration_ms'),
  ('game_match_players', 'is_valid'), ('game_match_players', 'finalized_at'),
  ('python_block_runs', 'run_status'), ('python_block_runs', 'finished_at'), ('python_block_runs', 'attempts_used'),
  ('python_block_runs', 'remaining_ms_at_clear'), ('python_block_runs', 'xp_status'), ('python_block_runs', 'xp_awarded'),
  ('member_levels', 'total_xp'), ('member_levels', 'level'), ('member_levels', 'updated_at')
) AS u(tbl, col)
WHERE NOT has_column_privilege(app.role, 'public.' || u.tbl, u.col, 'UPDATE')
UNION ALL
SELECT 'games', 'UPDATE (아무 컬럼 하나)' FROM app
WHERE NOT has_any_column_privilege(app.role, 'public.games', 'UPDATE');
```

### 1-5. 백업과 기존 기능

- [ ] 최근 DB 백업이 있고, 복구 방법과 담당자가 정해져 있습니다([백업 및 장애 복구 가이드](operations/05_BACKUP_RECOVERY.md)).
- [ ] 082 적용 직전에 백업을 한 번 더 받았습니다.
- [ ] `/health`, `/health/db`, `/health/schema`가 정상입니다.
- [ ] 로그인, 게시판, IT 퀴즈, LINUX QUEST, 마이페이지 XP를 배포 전에 한 번 확인했습니다. 배포 뒤 비교 기준으로 씁니다.

## 2. 배포 순서

`main`에 병합하면 Backend 워크플로와 Frontend 워크플로가 **각각 바로 시작됩니다.** 둘 사이의 순서는 보장되지 않습니다. 그래서 순서는 게임 상태(`DRAFT`)로 지킵니다. Frontend가 먼저 나가도 경기는 시작되지 않습니다.

`develop`에 병합할 때는 배포되지 않습니다.

1. **전제 확인:** 1절을 모두 확인합니다.
2. **082 적용:** 사용자가 적은 시간에 실행합니다. 새 표의 외래키를 만드는 동안 `game_match_players`를 잠시 잠그며, 5초 안에 잠금을 얻지 못하면 전체를 취소합니다. 취소되면 바뀐 것이 없으니 잠시 뒤 다시 실행합니다.
   ```bash
   # 소유 계정 이름은 1-4에서 확인한 값
   psql -X -v ON_ERROR_STOP=1 -d playmate -c 'SET ROLE playmate_app' -f database/sql/082_python_block.sql
   ```
   한 번 더 실행해도 안전합니다. 두 번째부터는 정의만 검사하고 아무것도 바꾸지 않습니다.
3. **DRAFT 확인:** 결과가 `python-block | DRAFT`인지 봅니다. 1-4의 권한 조회도 실행합니다.
   ```sql
   SELECT slug, status FROM public.games WHERE slug = 'python-block';
   ```
4. **코드 배포:** 승인된 PR을 `main`에 병합합니다. Backend 워크플로가 끝나고 `PLAYMATE_HEALTHCHECK_SUCCESS`가 나왔는지 확인합니다.
5. **기존 기능 확인:** 1-5에서 본 기능을 다시 확인합니다.
6. **준비 상태 확인:** 로그인한 상태로 `/api/gamezone/python-block/config`를 조회합니다.

   | 값 | 정상 |
   |---|---|
   | `available` | `true` |
   | `can_start`, `reason` | `false`, `GAME_NOT_PUBLISHED` |
   | `xp_available` | `true` |
   | `difficulties[].problem_count` | 400, 350, 250 |

7. **Frontend 확인:** Frontend 워크플로가 끝났는지 보고, `DRAFT` 화면이 아래 설명과 같은지 확인합니다.
8. **공개:** 승인을 받고 운영자 계정으로 실행합니다. 바뀐 행이 1개인지 확인하세요. 화면에는 최대 30초 뒤에 반영됩니다.
   ```sql
   UPDATE public.games SET status = 'PUBLISHED', updated_at = NOW()
   WHERE slug = 'python-block' AND status = 'DRAFT';
   ```
9. **스모크 테스트:** 승인된 테스트 회원으로 확인합니다. 이 기록과 XP, 랭킹 점수는 운영에 남으므로 테스트에 쓸 회원과 횟수를 미리 정하세요.
   - [ ] EASY 시작, 오답 1회, 정답, 결과와 XP
   - [ ] 새로고침 뒤 남은 시간과 블록 순서 유지
   - [ ] NORMAL 시작 후 포기
   - [ ] 내 기록과 랭킹
   - [ ] LINUX QUEST와 IT 퀴즈가 전과 같음

### DRAFT일 때 화면

- 게임 목록의 Code Shuffle 카드는 상태와 관계없이 보입니다.
- "게임하기"를 누르면 시작 화면에 "아직 공개되지 않은 게임이에요. 공개되면 바로 도전할 수 있어요."가 나오고 시작 버튼은 눌리지 않습니다.
- 규칙, 내 기록, 랭킹은 볼 수 있습니다.
- 시작 요청을 직접 보내도 서버가 403(`GAME_NOT_PUBLISHED`)으로 거절합니다.
- Frontend만 먼저 배포되어 API가 아직 없으면 "요청한 정보를 찾을 수 없어요."와 다시 시도 버튼이 나옵니다. Backend 배포가 끝나면 정상 화면이 나옵니다.

## 3. 중단과 복구

### 새 경기 막기

가장 먼저 하는 조치입니다. 코드를 되돌리지 않아도 됩니다.

```sql
UPDATE public.games SET status = 'DRAFT', updated_at = NOW() WHERE slug = 'python-block';
```

잠시 멈출 때는 `DRAFT`, 서비스를 끝낼 때는 `ARCHIVED`를 씁니다. 둘 다 새 경기를 막습니다. 시작할 때마다 DB 상태를 다시 확인하므로, 화면 표시와 달리 차단은 바로 적용됩니다.

### 진행 중인 경기와 기존 기록

- 이미 시작한 경기는 끝까지 할 수 있습니다. 저장된 스냅샷으로 채점하고 점수와 XP도 정상 처리합니다.
- 제한 시간이 가장 긴 HARD도 180초입니다. 비공개로 바꾸고 3분이 지나면 제출할 수 있는 경기는 없습니다.
- 시간이 지난 경기는 상태가 `RUNNING`으로 남아 있을 수 있습니다. 회원이 다시 들어올 때 시간 초과로 정리되므로 직접 고치지 않습니다.
- 기록, 점수, XP는 그대로 둡니다. 잘못된 문제 때문이라도 직접 지우거나 고치지 말고 처리 방법을 먼저 정합니다.

### 코드 되돌리기

1. `DRAFT`로 바꾸고 3분을 기다립니다.
2. Frontend를 이전 버전으로 되돌립니다. 그래야 없는 API를 부르지 않습니다.
3. Backend를 이전 버전으로 되돌립니다. `main`에서 되돌리는 커밋을 만들면 두 워크플로가 함께 실행되는데, 이미 `DRAFT`이므로 순서가 바뀌어도 경기는 시작되지 않습니다.
4. 082는 그대로 둡니다. 이전 코드는 새 표를 쓰지 않습니다.
5. 공용 랭킹 뷰에는 이미 쌓인 Code Shuffle 점수가 남습니다.

### 082 rollback

`082_python_block_rollback.sql`은 **한 번도 쓰지 않은 082를 없앨 때만** 씁니다. 경기, 제출, XP 이력이 하나라도 있으면 아무것도 지우지 않고 멈춥니다. 이때 이력을 지워서 통과시키지 마세요.

API가 켜져 있을 때는 실행하지 않습니다. 실행하는 동안 새 경기 요청이 기다리게 되고, 표가 없어진 뒤에는 Code Shuffle 요청이 모두 실패합니다. 이력이 없더라도 `DRAFT` 전환, 코드 되돌리기, rollback 순서로 진행합니다.

### 오류가 났을 때 볼 것

```bash
sudo journalctl -u playmate-api --since "30 min ago" | grep python-block
```

| 로그 또는 상태 | 뜻 | 할 일 |
|---|---|---|
| `python-block 준비 안 됨(SCHEMA_MISSING)` | 082가 없거나 컬럼, 트리거, 제출 UNIQUE가 다름 | 로그에 나온 항목 확인 |
| `python-block XP 준비 안 됨`, `xp_reason` | XP 표, 권한, 정책 문제. 게임은 계속됨 | 1-3, 1-4 확인 |
| `XP 미지급(UNAVAILABLE)` | 그 경기의 XP를 주지 못함. 결과는 저장됨 | 원인을 고친 뒤 지급 방법을 따로 결정. 자동으로 다시 주지 않음 |
| `reason: BANK_INVALID` | 문제 파일 오류. 새 경기만 막힘 | 문제은행 검사 후 다시 배포 |
| `스냅샷 복원 실패`, `메타데이터 불일치` | 저장된 경기 데이터가 손상됨 | `DRAFT` 전환 후 해당 `match_id` 조사 |
| 시작 요청만 500 | `games`의 `UPDATE` 권한이 없을 수 있음 | 1-4의 권한 조회 |
| 503 | DB 연결 문제 | `/health/db` 확인 |

경기 상태를 한눈에 보는 조회입니다.

```sql
SELECT run_status, xp_status, count(*) AS runs, max(created_at) AS latest
FROM public.python_block_runs
GROUP BY run_status, xp_status
ORDER BY run_status, xp_status;
```

## 4. 문제은행 유지보수

작성 규칙과 검사 방법은 [문제은행 관리 안내](CODE_SHUFFLE_PROBLEM_BANK.md)에 있습니다. 배포할 때 필요한 것만 정리합니다.

| 상황 | 처리 |
|---|---|
| 새 문제 | 다음 번호로 추가하고, 문제 수를 검사하는 테스트도 고칩니다 |
| 오타, 빠진 정답 | 같은 ID에서 고치고 `version`을 1 올립니다 |
| 풀 수 없거나 정답이 틀림 | `retired`로 바꿉니다. 문제 하나 때문에 게임 전체를 닫을 필요는 없습니다 |

- 배포 전에 정적 검사, 실행 검증, 유사도 검사와 문제은행 테스트를 실행합니다. 파일 하나만 잘못되어도 새 경기를 모두 시작할 수 없습니다.
- 문제은행은 프로세스마다 처음 한 번 읽어 메모리에 둡니다. 파일을 바꾸면 **Backend를 다시 시작해야** 반영됩니다. 운영 배포는 자동으로 재시작합니다. 로컬에서는 서버를 껐다 켜세요. `--reload`는 JSON 변경을 알아채지 못합니다.
- 이미 시작했거나 끝난 경기는 시작할 때 저장한 스냅샷을 씁니다. 문제를 고치거나 `retired`로 바꿔도 결과와 점수는 달라지지 않습니다.

## 5. 비용과 자원

새 EC2, Lambda, SQS, Redis, 외부 채점 서비스, AI API, 상시 실행 프로세스가 없습니다. 인프라 설정과 의존성 파일도 바뀌지 않았습니다. 게임 중에 Python 코드를 실행하지 않고 블록 순서만 비교합니다.

그래도 사용량에 따라 다음이 늘어납니다. 실제 청구액은 확인하지 않았으므로 비용이 0원이라고 볼 수는 없습니다.

| 항목 | 측정값 또는 근거 |
|---|---|
| DB 저장량 | 경기 1건에 약 6KB(인덱스 포함, 제출 기록 제외). 10만 경기면 약 600MB. 백업과 스냅샷 크기도 함께 늘어납니다 |
| Backend 메모리 | 문제은행 약 3MB × 프로세스 수 |
| Backend 시작 부담 | 첫 요청에서 문제은행을 읽는 데 약 0.6초(개발 PC 기준) |
| 요청 수 | 한 경기에 10회 안팎. 화면을 켜 둔 동안 반복해서 조회하지 않고, 타이머는 브라우저가 계산합니다 |
| Frontend 전송량 | 게임 화면 코드만 늘어납니다. 문제는 번들에 들어 있지 않습니다 |

경기 기록을 자동으로 지우는 기능은 없습니다. 저장량이 문제가 되면 보관 정책을 따로 정해야 합니다.
