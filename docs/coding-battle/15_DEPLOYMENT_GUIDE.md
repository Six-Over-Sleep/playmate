# 15. 인프라 및 배포 환경 준비

- Issue: #277
- Version: v0.8
- Branch: feature/277-battle-deployment
- Status: 운영 배포 보류

## 1. 작업 범위

Redis, Nginx, CloudFront, Python Runner 운영 설정과
CI 검증 환경을 준비한다.

실제 AWS 배포 및 운영 DB 변경은 수행하지 않는다.

## 2. 브랜치 전략

feature/277-battle-deployment
    -> feature/coding-battle
    -> develop

main 병합은 팀 전체 개발 완료 및 승인 이후 진행한다.

## 3. 운영 아키텍처

- Frontend: 기존 S3 및 CloudFront
- Backend: 기존 EC2, Nginx, FastAPI
- Database: 기존 PostgreSQL
- Redis: 기존 EC2 내부 전용 인스턴스
- Python Runner: 별도 HTTPS Origin 정적 호스팅
- CI/CD: GitHub Actions

Python 코드는 사용자 브라우저의 Pyodide Worker에서
실행한다. Judge0 서버를 별도로 구축하지 않는다.

브라우저 채점은 신뢰 가능한 서버 채점과
동일한 보안 수준을 보장하지 않는다.

## 4. Redis 설정

| 항목 | 설정 |
|---|---|
| Version | Redis 7.0.15 |
| Bind | 127.0.0.1 |
| Port | 6379 |
| Maxmemory | 64 MiB |
| Maxclients | 64 |
| Eviction | noeviction |
| Persistence | Disabled |
| Authentication | ACL |
| Key scope | playmate:battle:* |
| Channel scope | playmate:battle:* |

Redis는 임시 상태를 관리한다.
경기와 제출 결과는 PostgreSQL을 기준으로 한다.

## 5. WebSocket

- Path: /api/ws/coding-battle
- Upstream: 127.0.0.1:8000
- HTTP/1.1 Upgrade
- Read/send timeout: 75초
- Cache disabled
- Cookie 및 Origin 전달
- 기존 CloudFront Origin Guard 유지

운영 활성화 전에 CloudFront Origin HTTPS와
실제 WSS 연결을 검증해야 한다.

## 6. Python Runner

- 별도 HTTPS Origin 사용
- 정적 실행 파일 8개
- 전체 용량 약 12.92 MiB
- 부모 페이지 Origin 제한
- Worker 하위 Worker 생성 제한
- WASM MIME Type 검증
- 동일 호스트 사용 차단

response-headers.json은 보안 설정 명세이며
공개 S3 업로드 대상에서 제외한다.

실제 도메인과 쿠키 격리 정책은 배포 전에 확정한다.

## 7. 환경변수

Backend:

- APP_ENV=production
- PLAYMATE_BATTLE_ENABLED=0
- PLAYMATE_BATTLE_REDIS_URL

Frontend:

- VITE_CODING_BATTLE_LIVE=0
- VITE_CODING_BATTLE_RUNNER_ORIGIN

Redis 인증정보는 SSM SecureString으로 관리한다.

현재 운영 활성화는 코드 수준에서도 차단된다.
활성화 시 별도의 코드 검토가 필요하다.

## 8. CI/CD

coding-battle-ci.yml은 검증 전용이다.

- Backend 및 Redis 테스트
- Deployment Preflight
- Frontend 회귀 테스트
- Runner HTTP 및 Bridge 테스트
- Runner 패키징
- Production Build
- npm audit

AWS 인증 및 배포 권한을 부여하지 않는다.
기존 운영 배포 워크플로우는 변경하지 않는다.

## 9. 운영 모니터링

| 지표 | 경고 | 위험 |
|---|---|---|
| EC2 CPU | 70% | 85% |
| EC2 Memory | 70% | 85% |
| Redis Memory | 45 MiB | 57 MiB |
| Redis Connections | 40 | 55 |
| WebSocket Connections | 8 | 12 |
| API P95 | 500ms | 1000ms |
| API 5xx | 1% | 5% |
| Cleanup 미실행 | 30초 | 60초 |

초기 제안값이며 실제 부하 테스트 후 확정한다.
Redis 모니터링 권한은 애플리케이션 ACL과 분리한다.

## 10. 비용

기존 EC2 및 PostgreSQL을 재사용한다.
별도의 Judge0 EC2는 생성하지 않는다.

추가 비용 검토 대상:

- Runner 전용 S3 저장 및 요청
- CloudFront 요청 및 데이터 전송
- CloudWatch 지표 및 경보
- 필요 시 EC2 사양 변경

Runner 전체 파일을 1000회 다운로드하면
약 12.62 GiB의 전송량이 발생한다.

현재 단계에서 추가 AWS 리소스 생성은 없다.

## 11. 운영 배포 전 필수 조건

- 팀 전체 개발 완료 및 배포 승인
- 운영 DB 백업 및 복원 검증
- 마이그레이션 번호 충돌 검사
- 080 마이그레이션 검증
- 문제 데이터 적재 및 공개 정책 승인
- Redis ACL 및 리소스 여유 검증
- CloudFront HTTPS/WSS 검증
- Runner Origin 및 CSP 검증
- 실제 사용자 2명 통합 테스트
- 부하 및 장애 복구 테스트
- 운영 활성화 코드 검토

기존 seed_coding_battle.py는 격리 테스트 DB 전용이다.
운영 데이터 적재 도구는 별도로 작성하고 검증한다.

## 12. 롤백 절차

1. 신규 경기 진입 차단
2. 진행 중인 경기 및 제출 상태 확인
3. 기존 경기 정산 또는 안전한 종료
4. 기능 비활성화
5. 이전 Frontend 및 Backend 버전 복원
6. Nginx 및 CloudFront 설정 복원
7. 기존 API 및 DB 헬스체크

진행 중인 경기가 있는 Redis는 임의 초기화하지 않는다.

코딩 배틀 데이터가 존재할 경우 DB 롤백 SQL의
실행이 제한된다. 데이터 강제 삭제는 금지한다.

## 13. 확인된 테스트 결과

| 항목 | 결과 |
|---|---|
| Redis ACL | 11 PASS |
| Nginx configuration | PASS |
| WebSocket Proxy | 7 PASS |
| Frontend Regression | 293 PASS |
| Runner Bridge and Export | 36 PASS |
| Runner Package | 8 files |
| Runner Asset Size | 12.92 MiB |
| Production Build | PASS |

Backend 최종 회귀 및 GitHub Actions 결과는
PR에 실제 실행 결과를 기록한다.

## 14. 후속 작업

#278에서 통합 QA, 보안, 동시성 및 부하 검증을 수행한다.

Redis 장애 및 서버 재시작으로 인한 잘못된
이탈 판정 가능성도 추가 검증한다.

최종 병합 대상은 develop이며 main 병합은 보류한다.


## 15. #278 최종 QA 결과

최신 검증 결과: 16_FINAL_QA_REPORT.md.

개발 환경의 통합 테스트와 운영 배포 검증을 구분한다.
운영 활성화 차단 정책은 그대로 유지한다.
