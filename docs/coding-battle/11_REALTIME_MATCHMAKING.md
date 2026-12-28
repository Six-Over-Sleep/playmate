# 11. Redis 및 WebSocket 자동 매칭

## 1. 개발 개요

- Issue: #273
- Branch: feature/273-battle-matchmaking
- Base: feature/coding-battle
- Version: v0.4

## 2. 기술 구성

| 구분 | 기술 |
|---|---|
| Backend | FastAPI, Python 3.13 |
| Frontend | React 19, Vite 8 |
| 매칭 | Redis 7.0.15, redis-py 6.4 |
| 동시성 | Redis Lua Script, PostgreSQL Lock |
| 실시간 통신 | WebSocket, Redis Pub/Sub |
| 경기 저장 | PostgreSQL |
| 실행 환경 | Monaco Editor, Pyodide, Web Worker |

## 3. 구현 기능

- 난이도별 FIFO 대기열
- 동일 난이도 사용자 1:1 자동 매칭
- 자기 자신과의 매칭 차단
- 중복 매칭 및 중복 예약 차단
- 대기열 TTL 및 티켓 기반 취소
- Redis 예약과 PostgreSQL 경기 생성 연동
- 동일 예약 ID의 경기 생성 멱등성
- DB 커밋 결과 불명확 시 예약 유지
- 사용자별 Pub/Sub 이벤트 채널
- Discord 세션 및 Origin 검증
- WebSocket Heartbeat 및 연결 수 제한
- 실제 참가자 닉네임 및 프로필 표시
- Python 실행 환경 준비 확인
- 양쪽 참가자 준비 완료 처리
- 서버 기준 3초 카운트다운
- 동일 문제 및 경기 마감 시각 제공
- 시작 전 문제 및 비공개 테스트 데이터 보호
- 시작 전 경기 취소
- 기존 개발용 데모와 실제 매칭 모드 분리

## 4. REST API

공통 Prefix: /api/coding-battle

| Method | Endpoint | 기능 |
|---|---|---|
| POST | /queue | 매칭 신청 |
| GET | /queue | 매칭 및 활성 경기 상태 조회 |
| DELETE | /queue/{ticket_id} | 매칭 취소 |
| POST | /queue/reconcile | 예약 재처리 |
| GET | /matches/{match_id} | 참가자용 경기 조회 |
| POST | /matches/{match_id}/ready | 준비 완료 |
| POST | /matches/{match_id}/cancel | 시작 전 경기 취소 |

매칭 신청 body는 difficulty만 허용한다.
준비 완료 body는 runtime_ready: true를 사용한다.
회원 ID는 기존 세션에서 확인한다.
경기 및 회원 ID는 응답에서 문자열로 전달한다.
문제는 시작 시각 도달 후 playing 상태에서 공개한다.

## 5. WebSocket

Endpoint: /api/ws/coding-battle

| Event | Direction |
|---|---|
| ping | Client to Server |
| session.resume | Client to Server |
| pong | Server to Client |
| queue.snapshot | Server to Client |
| queue.joined | Server to Client |
| queue.cancelled | Server to Client |
| match.found | Server to Client |
| match.snapshot | Server to Client |
| battle.countdown | Server to Client |
| battle.started | Server to Client |
| battle.finishing | Server to Client |
| error | Server to Client |

Redis Pub/Sub는 변경 신호 전달에 사용한다.
실제 상태는 PostgreSQL 및 Redis에서 다시 조회한다.
이벤트 누락 시 REST 재조회로 상태를 보완한다.

## 6. 초기 운영 정책

| 항목 | 설정 |
|---|---|
| 대기열 TTL | 120초 |
| 난이도별 최대 대기열 | 1000명 |
| WebSocket 연결 제한 | 프로세스당 12개 |
| 메시지 최대 크기 | 2048 bytes |
| 메시지 빈도 | 5초당 10회 |
| Heartbeat Timeout | 45초 |
| 세션 재검증 | 30초 |
| 일반 상태 갱신 | 15초 |
| 카운트다운 갱신 | 0.5초 기준 |
| 경기 시작 | 양쪽 준비 완료 후 3초 |
| 하 제한 시간 | 180초 |
| 중 제한 시간 | 300초 |
| 상 제한 시간 | 600초 |

연결 제한 및 갱신 주기는 개발 초기 설정이다.
실제 처리 지연과 운영 용량은 배포 전 부하 테스트로 검증한다.

## 7. 환경변수

| Variable | Description |
|---|---|
| PLAYMATE_BATTLE_ENABLED | 백엔드 개발 기능 활성화 |
| PLAYMATE_BATTLE_REDIS_URL | Redis 연결 주소 |
| VITE_CODING_BATTLE_LIVE | 프론트엔드 실제 매칭 활성화 |
| BACKEND_PROXY_TARGET | 로컬 FastAPI 프록시 |

실제 매칭은 현재 개발 환경에서만 활성화된다.
운영 Redis 주소, 비밀번호, 세션 키는 저장소에 커밋하지 않는다.

## 8. 검증 결과

- 코딩 배틀 백엔드 자동화 테스트: 122/122 PASS
- 프론트엔드 단위 및 회귀 테스트: 182/182 PASS
- 실제 PostgreSQL 난이도별 경기 생성: PASS
- 참가자 등록 및 중복 예약 검증: PASS
- 준비 상태 및 서버 카운트다운: PASS
- 시작 전 문제 비공개: PASS
- 동일 문제 및 마감 시각: PASS
- 경기 취소: PASS
- 테스트 행 롤백 및 DRAFT 상태 복원: PASS
- Vite production build: PASS

## 9. 제한사항 및 후속 이슈

- 실제 브라우저 두 개의 통합 검증: #278
- 실제 제출 API 및 채점 결과 반영: #274
- 승패 판정, 경기 종료 및 전적: #275
- 재접속, 연결 상태, 예약 정리 및 장애 복구 강화: #276
- 운영 기능 활성화, Redis 및 WSS 배포: #277
- 동시 DB 연결 간 커밋 경합 및 부하 검증: #278
- 경기 상태 버전 및 이벤트 순서 관리: 후속 구현
- 공식 제출과 경기 종료는 실제 매칭 모드에서 비활성화한다.
- 브라우저 실행 환경 준비 보고는 서버 측 실행 증명이 아니다.

실제 Discord 계정 두 개를 사용하는 검증은
AWS 배포 이후 통합 QA 단계에서 진행한다.
