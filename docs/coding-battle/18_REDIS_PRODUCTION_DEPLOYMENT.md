# 18. 코딩 배틀 Redis 운영 환경 구축 결과

| 항목 | 내용 |
|---|---|
| 프로젝트 | PLAYMATE |
| 관련 이슈 | #309 |
| 작업 브랜치 | `feature/309-battle-redis` |
| 작업 일자 | 2026-12-28 |
| 구축 상태 | Redis 운영 인프라 구축 완료, WebSocket 프록시 설정 완료 |
| 서비스 상태 | 코딩 배틀 운영 기능 비활성화 |
| 병합 대상 | `develop` (예정) |

## 1. 구축 목적

실시간 1:1 코딩 배틀의 매칭 대기열, 경기 예약, 사용자 접속 상태, 실시간 이벤트 전달 및 API 요청 제한을 처리하기 위해 Redis 운영 환경을 구축한다.

기존 AWS EC2 인스턴스를 재사용하여 별도의 ElastiCache 또는 EC2 인스턴스를 생성하지 않고 추가 인프라 비용을 최소화한다. 경기 결과와 경험치(XP)는 기존 PostgreSQL에 저장하여 데이터 정합성과 영속성을 유지한다.

## 2. 운영 서버 환경

| 항목 | 확인 결과 |
|---|---|
| 운영체제 | Ubuntu 24.04 LTS |
| CPU | 2 vCPU |
| 전체 메모리 | 1.9 GiB |
| 설치 전 가용 메모리 | 약 1.0 GiB |
| 디스크 | 총 19 GiB 상당, 여유 약 12 GiB (시스템 출력 기준) |
| 백엔드 | FastAPI, systemd 서비스 |
| 리버스 프록시 | Nginx |
| 영구 저장소 | PostgreSQL (AWS RDS) |
| 프론트엔드 | React, S3, CloudFront |

기존 FastAPI, Discord Gateway, 뉴스 적재 서비스 및 Nginx 실행 환경을 유지한다.

## 3. Redis 운영 설정

| 설정 항목 | 적용값 | 적용 목적 |
|---|---|---|
| Redis 버전 | 7.0.15 | Ubuntu 패키지 기반 설치 |
| 실행 서비스 | `redis-server.service` | systemd 기반 자동 실행 및 관리 |
| 바인딩 | `127.0.0.1`, `::1` | 외부 네트워크 접근 차단 |
| 포트 | 6379 | EC2 내부 연결 |
| 논리 DB 개수 | 1 | 코딩 배틀 전용 DB 0 사용 |
| 최대 메모리 | 64 MiB (67,108,864 bytes) | 기존 EC2 메모리 자원 보호 |
| 메모리 초과 정책 | `noeviction` | 진행 중인 매칭 상태의 임의 삭제 방지 |
| 최대 연결 수 | 64 | 연결 자원 사용량 제한 |
| Protected Mode | 활성화 | 비인가 접근 방어 |
| RDB 스냅샷 | 비활성화 | 임시 데이터의 디스크 저장 방지 |
| AOF | 비활성화 | 임시 데이터의 로그 저장 방지 |
| 인증 | ACL | 계정별 최소 권한 적용 |

`maxmemory`는 Redis의 데이터 메모리 관리 기준이며 프로세스 전체 RSS의 상한은 아니다. `noeviction` 정책에서는 메모리 한도 도달 시 일부 쓰기 요청이 실패할 수 있으므로 메모리 사용량 및 오류를 모니터링해야 한다.

## 4. 인증 및 보안 설정

### 4.1 계정 분리

| 계정 | 권한 및 용도 |
|---|---|
| `default` | 비활성화 |
| `battle` | 코딩 배틀 애플리케이션 전용 계정. 매칭, 접속 상태, Lua Script, Pub/Sub, 요청 제한에 필요한 명령어만 허용 |
| `ops` | 설정 관리, 모니터링 및 장애 대응을 위한 관리자 계정 |

`battle` 계정은 `playmate:battle:*` 패턴에 해당하는 Key 및 Pub/Sub 채널에만 접근하도록 제한한다. CONFIG, FLUSHDB, FLUSHALL, SHUTDOWN, ACL 관리 등 애플리케이션에 불필요한 관리자 명령은 허용하지 않는다.

### 4.2 인증 정보 관리

| 파일 | 소유자 | 권한 |
|---|---|---|
| `/etc/playmate/api.env` | root:root | 600 |
| `/etc/playmate/redis-ops.password` | root:root | 600 |
| `/etc/redis/playmate-battle-users.acl` | root:redis | 640 |

- 인증 정보는 운영 서버 내부에서 생성 및 저장한다.
- 실제 비밀번호, ACL 비밀번호 해시, 접속 URL의 인증 정보는 GitHub에 커밋하지 않는다.
- AWS SSM Parameter Store SecureString을 통한 인증 정보 중앙 관리는 후속 작업으로 진행한다.

## 5. WebSocket 통신 환경

CloudFront의 기존 `/api/*` Behavior를 재사용하도록 WebSocket 경로를 변경하였다. 별도의 Behavior를 추가하거나 CloudFront 요금제를 변경하지 않았다.

| 항목 | 변경 전 | 변경 후 |
|---|---|---|
| WebSocket 경로 | `/ws/coding-battle` | `/api/ws/coding-battle` |
| CloudFront 라우팅 | 신규 Behavior 필요 | 기존 `/api/*` 재사용 |
| Vite 프록시 | 기존 경로 | 전용 WebSocket 경로를 일반 `/api` 프록시보다 먼저 선언 |

### 5.1 CloudFront 설정

| 항목 | 확인값 |
|---|---|
| 경로 패턴 | `/api/*` |
| 원본 | `playmate-ec2-api` |
| Viewer Protocol Policy | Redirect HTTP to HTTPS |
| Cache Policy | CachingDisabled |
| Origin Request Policy | AllViewerExceptHostHeader |
| Response Headers Policy | SecurityHeadersPolicy |

기존 REST API 설정을 유지한다. CloudFront와 EC2 사이의 HTTPS 적용 여부 및 실제 인증된 WSS 핸드셰이크는 운영 활성화 전에 별도로 검증해야 한다.

### 5.2 Nginx 설정

| 항목 | 운영 서버 적용값 |
|---|---|
| 전용 경로 | `/api/ws/coding-battle` |
| Upstream | `http://127.0.0.1:8000` |
| HTTP 버전 | 1.1 |
| Upgrade / Connection 헤더 | 적용 |
| Read / Send Timeout | 120초 |
| Proxy Buffering | 비활성화 |

기존 프록시 설정을 복제하고 WebSocket 전용 설정을 추가하는 방식으로 적용하였다. Nginx 설정 검사, Reload 및 Health Check(`nginx-ok`)를 통과하였다.

저장소의 인프라 설정은 배포 참조용이다. 운영 설정과 참조 설정 간 타임아웃(120초/75초), 명시적 Cookie·Origin 전달 및 추가 보안 지시어 등의 세부 차이는 운영 활성화 전에 최종 검토해야 한다. 기존 Origin Guard를 제거하거나 운영 Nginx 설정 전체를 참조 파일로 덮어쓰지 않는다.

## 6. 데이터 저장 및 처리 책임

| 저장소 | 관리 대상 |
|---|---|
| Redis | 매칭 대기열, 매칭 예약, 접속 상태 및 Heartbeat, Pub/Sub 이벤트, API 요청 제한 카운터 |
| PostgreSQL | 경기 기록, 코드 제출 기록, 최종 승패, XP 지급 원장, 회원 레벨 |

Redis는 실시간 임시 상태를 처리하며 경기 결과의 최종 진실 공급원(Source of Truth)은 PostgreSQL이다. Redis 재시작으로 임시 상태가 유실될 수 있지만, 이미 확정된 PostgreSQL 경기 결과와 XP 기록을 Redis로 대체하지 않는다.

## 7. 주요 변경 사항

- 백엔드 WebSocket 라우터 및 관련 테스트 경로 변경
- 프론트엔드 WebSocket 접속 URL 및 Vite 프록시 우선순위 수정
- CloudFront 배포 참조 설정 및 Nginx 프록시 설정 수정
- Redis 버전, 포트, 메모리 상한 관련 배포 명세 및 문서 정리
- Redis 7.0 호환 ACL 설정 적용 (`CLIENT SETINFO` 권한 제거)
- Preflight, WebSocket 프록시 검증 및 Redis 장애 복구 스크립트 수정
- pytest 9.2.0을 운영 의존성이 아닌 개발 의존성으로 분리

## 8. 테스트 및 검증 결과

### 8.1 로컬 테스트

| 검증 항목 | 결과 | 비고 |
|---|---:|---|
| 백엔드 회귀 및 Redis 통합 테스트 | 392개 통과 | 실패 및 Skip 없음, 6.49초 |
| 프론트엔드 코딩 배틀 회귀 테스트 | 149개 통과 | 실패 없음 |
| Redis ACL 검증 | 11개 항목 통과 | Redis 7.0.15 격리 환경 |
| Redis 장애 복구 검증 | 14개 항목 통과 | Redis 7.0.15 격리 환경 |
| 프로덕션 빌드 | PASS | 1,467개 모듈 변환 |
| 배포 설정 Preflight | PASS | 저장소 참조 설정 검증 |
| Git Diff 검사 | PASS | 공백 관련 오류 없음 |

백엔드·프론트엔드 자동화 테스트 541개와 ACL·장애 복구 검증 항목 25개를 합하여 총 566개 테스트 및 검증 항목이 통과하였다. 이는 서로 다른 검증 실행의 결과를 합산한 수치이며 운영 E2E 테스트 통과를 의미하지 않는다.

Redis 통합 테스트 44개(매칭 22개, 접속 상태 17개, 요청 제한 5개)는 백엔드 392개 테스트에 포함되어 있다.

확인된 비차단 경고는 Starlette TestClient의 httpx 관련 DeprecationWarning 및 Vite의 대형 JavaScript 번들 경고이다. 해당 개선 작업은 이번 인프라 구축 범위에서 제외하였다.

### 8.2 운영 환경 검증

| 검증 항목 | 결과 |
|---|---|
| Redis systemd 실행 및 자동 시작 설정 | PASS |
| 관리자 및 애플리케이션 인증 | PASS |
| 비인증 접근 차단 | PASS |
| 애플리케이션의 관리자 명령 차단 | PASS |
| 허용 범위 외 Key 접근 차단 | PASS |
| Redis 런타임 자원 설정 | PASS |
| 외부 네트워크 접근 제한 | PASS |
| 인증 정보 파일 권한 | PASS |
| Nginx 설정 검사 및 Reload | PASS |
| Nginx Health Check | PASS |
| Redis, FastAPI, Nginx 서비스 실행 상태 | PASS |
| FastAPI 운영 Redis 실제 연동 | 미검증 (기능 비활성화) |
| CloudFront 인증된 WSS 연결 | 미검증 |
| 운영 DB 및 XP 지급 통합 검증 | DB 담당자 확인 대기 |

## 9. 장애 복구 정책

격리된 로컬 Redis에서 프로세스 장애, 연결 종료 및 재시작 상황을 검증하였다.

- Redis 장애 및 재시작 감지
- 양쪽 사용자의 불확실한 접속 만료 상황에서 안전한 처리
- 재접속 중 잘못된 승리 판정 방지
- 정상적으로 확인된 연결 종료 정책 유지
- 접속 상태 유실 시 임의 승패 판정 방지
- 매칭 대기열 유실 시 안전한 초기 상태 반환
- 재시작 이후 신규 매칭 정상 복구
- 테스트용 임시 컨테이너 자동 정리

Redis 접속 상태가 확인되지 않는 경우(unknown)를 확정적인 연결 종료로 해석하지 않는다. 장애 발생 자체를 패배나 XP 지급의 근거로 사용하지 않는다. 실제 운영 EC2에 장애를 발생시킨 것은 아니며 운영 부하 및 장애 대응 검증은 별도로 수행한다.

## 10. 롤백 절차

1. 코딩 배틀 운영 기능 플래그를 비활성화하고 신규 경기 진입을 차단한다.
2. 진행 중인 경기 및 제출 상태를 확인하고 필요한 정산 또는 안전한 종료를 수행한다.
3. 보호된 백업에서 Redis 설정과 해당 설정에 대응하는 인증 정보를 함께 복원한다.
4. Redis를 재시작하고 인증 및 런타임 설정을 검증한다.
5. 필요한 경우 Nginx 백업 설정을 복원하고 `nginx -t` 통과 후 Reload한다.
6. 기존 `/api/*` CloudFront Behavior를 유지한다.
7. Redis, FastAPI, Nginx 상태 및 기존 서비스 Health Check를 검증한다.

진행 중인 경기 데이터가 존재하는 Redis를 임의로 초기화하지 않는다. FLUSHALL 또는 FLUSHDB를 롤백 수단으로 사용하지 않는다. 운영 DB의 데이터 삭제 및 마이그레이션 롤백은 DB 담당자와 협의한다.

## 11. 비용 및 운영 모니터링

기존 EC2를 재사용하였으므로 이번 작업에서 신규 EC2, ElastiCache, CloudFront 배포 등의 AWS 리소스를 생성하지 않았다. 기존 인프라 이용료와 실제 트래픽에 따른 요금은 별도이며, 향후 Python Runner 호스팅 및 모니터링 비용은 이번 구축 결과에 포함하지 않는다.

| 모니터링 항목 | 경고 기준(안) | 위험 기준(안) |
|---|---:|---:|
| EC2 CPU 사용률 | 70% | 85% |
| EC2 메모리 사용률 | 70% | 85% |
| Redis 메모리 사용량 | 45 MiB | 57 MiB |
| Redis 연결 수 | 40개 | 55개 |
| WebSocket 연결 수 (프로세스당) | 8개 | 12개 |

위 수치는 초기 운영 기준안이며 실제 부하 테스트 이후 확정한다. 별도의 모니터링 경보가 이미 구축되었다는 의미는 아니다.

## 12. 운영 활성화 전 잔여 작업

- [ ] 운영 DB 담당자의 코딩 배틀 선행 마이그레이션 및 080, 083번 적용 확인
- [ ] 운영 문제 데이터 적재 및 공개 정책 검증
- [ ] CloudFront와 EC2 사이의 HTTPS 통신 검증
- [ ] 인증된 실제 WSS 핸드셰이크 검증
- [ ] 별도 HTTPS Origin 기반 Python Runner 배포
- [ ] Runner CSP, MIME Type 및 쿠키 격리 검증
- [ ] Redis 인증 정보 SSM SecureString 중앙 관리 및 배포 시 환경 변수 유지 검증
- [ ] 백엔드·프론트엔드 운영 활성화 차단 정책 검토 및 수정
- [ ] CI/CD 환경 변수 연동 및 배포 검증
- [ ] 실제 사용자 2명의 1:1 매칭, 제출, 승패 및 XP 지급 E2E 테스트
- [ ] 동시 접속 부하 및 운영 장애 대응 검증
- [ ] 브라우저 Pyodide 채점 결과 조작 위험 및 XP 악용 방지 검토
- [ ] 팀 운영 배포 승인

## 13. 최종 결론

Redis 운영 인프라 구축 및 ACL 보안 설정을 완료하였고, 로컬 Redis 통합 테스트와 장애 복구 검증을 통과하였다. Nginx WebSocket 전용 경로도 신규 API 경로에 맞추어 설정하였다.

다만 운영 환경의 실제 매칭 서비스, Python Runner, DB 마이그레이션 및 XP 지급 통합 검증은 완료되지 않았다. 따라서 `PLAYMATE_BATTLE_ENABLED=0` 및 프론트엔드 운영 활성화 차단 정책을 유지한다.

현재 변경사항의 병합 대상은 `develop`이며, `main` 운영 배포 및 서비스 활성화는 필수 조건을 충족할 때까지 보류한다. #309는 서비스 활성화까지 포함하므로 후속 범위가 분리되거나 완료되기 전까지 종료하지 않는다.
