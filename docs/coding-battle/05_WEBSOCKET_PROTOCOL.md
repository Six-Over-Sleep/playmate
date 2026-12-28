# 05. WebSocket 프로토콜 (초안)

## 1. 연결 및 인증

제안 경로: `wss://<api-host>/api/ws/coding-battle`. HTTPS/WSS, 기존 로그인 세션, 정확한 Origin 허용 목록을 사용한다. HTTP 인증 로직의 서명·session_version·사용자 ACTIVE 검증을 WS 연결에서도 동일하게 적용한다. 연결 후에도 권한 철회 및 세션 만료를 정책에 따라 반영한다. 임의의 member_id나 match_id 구독은 금지한다.

REST 상태 변경 및 WS 이벤트 수신으로 역할을 나눈다. Redis는 프로세스 간 전달에 사용하되 재생을 보장하는 저장소로 간주하지 않는다.

## 2. 공통 이벤트 봉투

```json
{
  "type":"battle.started",
  "event_id":"evt_123",
  "match_id":"123",
  "state_version":7,
  "server_now":"2026-12-19T00:00:00Z",
  "payload":{"started_at":"2026-12-19T00:00:00Z","deadline_at":"2026-12-19T00:03:00Z"}
}
```

`event_id` 중복은 무시한다. 경기 상태 버전은 경기 단위로 단조 증가한다. 동일 상태 변경에 다수 이벤트가 필요하면 하나의 상태 업데이트로 묶거나 이벤트 순번을 별도로 정의한다. 누락 또는 역순 수신 시 참가자용 스냅샷으로 복구한다. 매칭 단계 이벤트는 `ticket_id`를 사용하고 경기 버전과 별도 관리한다.

## 3. 이벤트 목록

| 방향 | 이벤트 | 데이터 및 처리 |
|---|---|---|
| C→S | session.resume | 마지막 경기/버전 힌트, 서버에서 실제 참가자 확인 |
| C→S | ping | 연결 확인 |
| S→C | pong | 서버 시각, 연결 확인 |
| S→C | queue.joined | 티켓, 난이도 |
| S→C | queue.cancelled | 취소 또는 최신 경기 상태 |
| S→C | match.found | 경기 ID, 참가자 공개 정보 |
| S→C | match.snapshot | 인증된 사용자 전용 전체 스냅샷 |
| S→C | player.ready_changed | 준비 상태 |
| S→C | battle.countdown | 시작 예정 시각(문제 미포함) |
| S→C | battle.started | 마감 시각 및 공개 문제 |
| S→C | submission.accepted | 본인 제출 ID, 잔여 기회 |
| S→C | submission.judged | 본인 채점 요약, 잔여 기회 |
| S→C | player.status_changed | 상대방 연결·준비·제출 기회 등 공개 상태 |
| S→C | battle.finishing | 마감 후 기존 제출 판정 대기 |
| S→C | battle.finished | 확정된 경기 결과 및 결과 조회 안내 |
| S→C | error | 안전한 오류 코드 |

상대방 코드, TC별 비공개 출력, 내부 채점 ID는 진행 중 전파하지 않는다. 최종 코드 비교는 권한 검증 REST 결과 API에서 조회한다.

## 4. 상태 전환

```mermaid
stateDiagram-v2
  [*] --> MAIN
  MAIN --> MATCHING: 신청
  MATCHING --> MAIN: 취소
  MATCHING --> WAITING: 매칭 완료
  WAITING --> MAIN: 시작 전 취소
  WAITING --> COUNTDOWN: 양측 준비
  COUNTDOWN --> PLAYING: 서버 시작 시각 도달
  PLAYING --> FINISHING: 마감 또는 판정 대기
  PLAYING --> RESULT: 결과 즉시 확정
  FINISHING --> RESULT: 판정 확정
  RESULT --> MAIN: 홈
  RESULT --> MATCHING: 재대결
```

COUNTDOWN 중 취소/이탈 처리 기준은 #275~276에서 확정한다. 재접속은 별도의 연결 상태이며 경기 진행 상태를 임의로 초기화하지 않는다.

## 5. 재접속 및 시간 동기화

- 네트워크 오류 발생 시 지수 백오프와 jitter를 적용하고 중복 연결을 정리한다. 초기 재접속 상한·heartbeat 주기는 #276에서 부하 검증 후 확정한다.
- 서버 연결 유예기간(초안 후보 30초)은 #276 확정 사항. 상대방에게 연결 끊김 상태를 전파하되 타이머는 지속한다.
- 재접속 시 인증 후 스냅샷을 가져오고 최신 서버 버전, 마감 시각, 잔여 제출 기회, 진행 중 채점을 복구한다.
- 제출 응답 유실 시 같은 request_id로 조회/재시도한다. 새 request_id 자동 생성으로 중복 차감하지 않는다.
- 클라이언트 시간은 시각 표시용이며 서버 접수·마감이 판정 기준이다. WS 메시지 크기, 연결 수, 요청 빈도를 제한한다.

#269의 로컬 setTimeout/Date.now 흐름은 이 프로토콜을 구현한 것이 아니다.
