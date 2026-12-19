# PLAYMATE 실시간 1:1 코딩 스피드 배틀

- 상위 이슈: [#268](https://github.com/Six-Over-Sleep/playmate/issues/268)
- 현재 이슈: #278
- 기준 브랜치: feature/278-battle-qa
- 문서 버전: v0.9 (최종 개발 QA)
- 작성 기준: #267 병합 기준 저장소 구조, #269 로컬 구현 대화 및 사용자가 제공한 빌드 로그

## 문서 목차

| 문서 | 내용 |
|---|---|
| [01_GAME_RULES.md](01_GAME_RULES.md) | 대결 규칙, 시간, 제출 및 판정 정책 |
| [02_ARCHITECTURE.md](02_ARCHITECTURE.md) | 시스템 구성, 실행·채점 분리, 개발 순서 |
| [03_DATABASE_DESIGN.md](03_DATABASE_DESIGN.md) | 기존 게임 테이블 재사용 및 확장 초안 |
| [04_API_SPECIFICATION.md](04_API_SPECIFICATION.md) | REST API 및 오류·권한 계약 초안 |
| [05_WEBSOCKET_PROTOCOL.md](05_WEBSOCKET_PROTOCOL.md) | 실시간 이벤트, 재연결, 상태 동기화 |
| [06_FRONTEND_STRUCTURE.md](06_FRONTEND_STRUCTURE.md) | 실제 UI 파일 구조 및 상태 전환 |
| [07_SECURITY_POLICY.md](07_SECURITY_POLICY.md) | 격리, 인증, 데이터 접근 및 운영 보안 |
| [08_TEST_PLAN.md](08_TEST_PLAN.md) | 현재 검증 결과 및 후속 테스트 계획 |
| [09_PYTHON_RUNTIME.md](09_PYTHON_RUNTIME.md) | Monaco, Pyodide, 실행 환경 구축 및 검증 결과 |

## 구현 범위

#269는 메인, 매칭, 대기실, 카운트다운, 대결, 결과 화면 및 개발 환경 임시 흐름을 구현한다. 실제 Python 실행, DB 적재, 채점, 사용자 간 통신, 전적 저장은 후속 이슈에서 구현한다. 운영 빌드에서는 임시 매칭을 시작할 수 없다.

| 이슈 | 구현 대상 |
|---|---|
| #269 | 설계 및 메인 UI |
| #270 | Monaco Editor, Pyodide, Worker |
| #271 | DB 설계, 문제 데이터 |
| #272 | Pyodide 공식 채점 및 서버 결과 검증 |
| #273 | Redis/WebSocket 자동 매칭 |
| #274 | 대결 및 제출 관리 |
| #275 | 승패 판정 및 경기 결과 |
| #276 | 재접속, 장애 처리 |
| #277 | AWS 인프라 및 배포 |
| #278 | 통합·보안·부하 검증 |

모든 하위 브랜치의 PR 대상은 `feature/coding-battle`이며, 작업 시작 전 최신 통합 브랜치를 반영한다. 전체 기능 검증 후 통합 브랜치를 `develop`으로 병합한다. API 경로·DB 신규 컬럼·운영 임계값은 제안이며, 구현 전 담당 이슈에서 확정한다.

#270에서는 Monaco Editor, Pyodide, 별도 Origin 기반
Python Runner, 공개 테스트 케이스 및 사용자 정의 입력 실행,
실행 중지, 대기실 실행 환경 검증을 구현했다.

자동화 테스트 192개 통과 및 DOMPurify 보안 패치를 검증했다.
실제 사용자 매칭 및 서버 채점은 후속 이슈에서 구현한다.
## 공식 채점 환경

- [10_BROWSER_JUDGE.md](10_BROWSER_JUDGE.md): 구현 및 검증 결과

## 실시간 자동 매칭

- [11_REALTIME_MATCHMAKING.md](11_REALTIME_MATCHMAKING.md)

#273의 실제 REST API 및 WebSocket 구현 명세는
11번 문서를 우선 기준으로 사용한다.
04~05번 문서에는 후속 이슈의 설계 초안이 포함되어 있다.

## 실시간 대결 및 제출 관리

- [12_LIVE_GAMEPLAY.md](12_LIVE_GAMEPLAY.md)

#274의 실제 제출 및 결과 보고 API는
12번 문서를 우선 기준으로 사용한다.

## 승패 판정 및 게임 결과

- [13_BATTLE_RESULT.md](13_BATTLE_RESULT.md)

개인 전적 화면은 전체 게임 공통 통합 작업으로 분리한다.

## 재접속 및 장애 복구

- [14_RECOVERY_AND_RESILIENCE.md](14_RECOVERY_AND_RESILIENCE.md)

#276에서 구현된 복구 정책과 운영 설정을 정리한다.


## 인프라 및 배포 준비

- [15_DEPLOYMENT_GUIDE.md](15_DEPLOYMENT_GUIDE.md)

운영 배포는 보류하며 develop 통합까지만 진행한다.


## 최종 통합 QA 및 사용자 가이드

- [16_FINAL_QA_REPORT.md](16_FINAL_QA_REPORT.md)
- [17_USER_GUIDE.md](17_USER_GUIDE.md)

최종 자동화 테스트 2649개 통과, 실패 0개.
백엔드 테스트 689개는 건너뛰었다.

실제 운영 배포 및 운영 환경 검증은 보류한다.
