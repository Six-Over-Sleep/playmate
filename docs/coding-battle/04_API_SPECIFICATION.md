# 04. REST API 명세 (초안)

## 1. 공통 계약

아래 경로는 `/api/coding-battle`을 기준으로 제안한다. 실제 FastAPI router 및 공통 오류 응답 형식은 #273~275에서 기존 프로젝트 관례와 대조 후 확정한다. 기존 로그인 세션 및 `get_current_member_id`의 검증 조건을 재사용한다. 사용자 ID를 요청 body에서 신뢰하지 않는다. 경기 리소스는 참가자만 접근한다. JSON UTF-8, 시간은 UTC ISO 8601, 64비트 DB ID는 JS 정밀도 손실을 피하기 위해 문자열로 전송하는 것을 제안한다.

| 메서드 | 경로 | 용도 | 이슈 |
|---|---|---|---|
| GET | `/config` | 난이도, 제한 시간, 제출 규칙 | #273 |
| POST | `/queue` | 난이도 매칭 신청 | #273 |
| DELETE | `/queue/{ticket_id}` | 매칭 취소(이미 경기 생성 시 스냅샷 반환) | #273 |
| GET | `/matches/current` | 활성 경기/매칭 상태 복구 | #276 |
| GET | `/matches/{match_id}` | 참가자용 경기 스냅샷 | #273~276 |
| POST | `/matches/{match_id}/ready` | 준비 여부 변경 | #273 |
| POST | `/matches/{match_id}/submissions` | 서버 채점 제출 | #274 |
| GET | `/matches/{match_id}/submissions/{submission_id}` | 본인 제출 상태 확인 | #274 |
| POST | `/matches/{match_id}/leave` | 시작 전 취소 또는 시작 후 포기 | #275 |
| GET | `/matches/{match_id}/result` | 최종 결과 및 허용 코드/해설 | #275 |
| GET | `/me/stats` | 누적 승·패·무승부 | #275 |
| GET | `/me/history?limit=20&cursor=...` | 개인 경기 기록 | #275 |

상태 변경 명령은 REST를 기본 경로로 두고 WS는 이벤트 수신 및 복구에 사용한다. 중복 구현이 필요하면 동일 도메인 서비스를 호출한다. 재대결은 새 POST `/queue`이다.

## 2. 요청·응답 예시

### 매칭 신청

```json
{"difficulty":"easy","request_id":"550e8400-e29b-41d4-a716-446655440000"}
```

202 응답 예시:

```json
{"ticket_id":"q_123","state":"MATCHING","difficulty":"easy"}
```

### 준비 변경

```json
{"ready":true,"request_id":"550e8400-e29b-41d4-a716-446655440001"}
```

200 응답은 최신 경기 스냅샷. 이미 카운트다운을 시작하면 준비 취소를 거절한다. 실제 실행 환경 준비 여부는 프론트가 확인하되, 서버 보안의 신뢰 근거로 사용하지 않는다.

### 경기 스냅샷

```json
{
  "match_id":"123",
  "phase":"PLAYING",
  "difficulty":"easy",
  "state_version":8,
  "server_now":"2026-12-19T00:00:05Z",
  "started_at":"2026-12-19T00:00:00Z",
  "deadline_at":"2026-12-19T00:03:00Z",
  "me":{"nickname":"나","ready":true,"remaining_attempts":3,"pending":false},
  "opponent":{"nickname":"상대방","ready":true,"remaining_attempts":3},
  "problem":{"id":"10","title":"두 정수의 합","public_tests":[{"stdin":"3 5\n","expected_stdout":"8\n"}]}
}
```

카운트다운 전에는 문제를 노출하지 않으며 시작 이전에는 `problem`을 제외한다. 예시 TC는 설명용 일부 데이터이다. 상대 코드, 비공개 TC, 모범 답안, 내부 채점 식별자은 포함하지 않는다.

### 제출

```json
{"request_id":"550e8400-e29b-41d4-a716-446655440002","language":"python","code":"a,b=map(int,input().split())\nprint(a+b)"}
```

202 응답 예시:

```json
{"submission_id":"456","status":"PENDING","remaining_attempts":2,"state_version":9}
```

잔여 횟수는 예약분을 제외한 현재 제출 가능 횟수. 시스템 오류 시 예약이 해제된다. 사용자 코드 외에 비공개 테스트, 자원 제한, 문제 ID를 클라이언트가 선택하도록 허용하지 않는다. 중복 요청은 동일 요청 결과를 반환한다. 동일 키에 다른 payload는 충돌로 거절한다.

### 최종 결과

```json
{
  "match_id":"123",
  "outcome":"win",
  "reason":"accepted",
  "elapsed_seconds":84,
  "used_attempts":1,
  "code":"print(sum(map(int,input().split())))",
  "opponent_code":null,
  "review":{"explanation":"두 정수를 읽어 합을 출력한다.","model_answer":"a,b=map(int,input().split())\nprint(a+b)"},
  "stats":{"wins":12,"losses":5,"draws":3}
}
```

`outcome`: win/loss/draw/void. 서버 결과는 최종 상태에서만 조회 가능하다. `code`는 서버에 제출한 본인 마지막 코드(미제출이면 null), 본인 로컬 초안은 UI에서 별도 표시한다. `opponent_code`는 상대의 마지막 제출만 반환하며 비공개 TC는 종료 후에도 미공개한다. 통계는 최종 결과 반영 후 조회한다. 위 값은 계약 예시이지 실제 전적이 아니다. 프론트 camelCase 변환은 API 어댑터에서 수행한다.

## 3. 오류 계약

| HTTP | 오류 코드 후보 | 처리 |
|---|---|---|
| 400/422 | INVALID_INPUT | 난이도·언어·크기·형식 오류 |
| 401 | UNAUTHENTICATED | 재로그인 |
| 403 또는 404 | MATCH_ACCESS_DENIED | 타인 경기 정보 노출 금지 |
| 409 | ALREADY_IN_MATCH / INVALID_PHASE | 최신 스냅샷 복구 |
| 409 | SUBMISSION_PENDING / ATTEMPTS_EXHAUSTED / DEADLINE_EXCEEDED | 기회 추가 차감 없이 거절 |
| 409 | IDEMPOTENCY_CONFLICT | 동일 키에 다른 요청 금지 |
| 429 | RATE_LIMITED | 재시도 제한 |
| 503 | SERVICE_UNAVAILABLE | 시스템 장애, 승인되지 않은 기회 차감 금지 |

인증·권한·시간·상태 검증은 서버에서 수행하며 응답에 스택트레이스 및 비공개 입력/출력을 노출하지 않는다. #269에서는 이 API를 호출하지 않는다.

## 브라우저 채점 변경 계약 (#272)

기존 제출 API는 #274에서 다음 흐름으로 확장한다.

- 코드 제출 접수 및 제출 기회 예약.
- 제출 ID 및 TC별 입력값 반환.
- 브라우저 Pyodide 실행.
- 제출 ID에 연결된 결과 보고 요청.
- 서버에서 결과 개수, 순서, 출력값, 만료 및 권한 검증.
- 기대 출력 비교 및 채점 상태 확정.

결과 보고에는 case_index, status, stdout을 사용한다.
기대 출력 및 모범 답안은 채점 요청에 포함하지 않는다.

실제 API 경로와 요청 제한은 #274에서 확정한다.
