# 19. Python Runner 운영 배포 및 베타 활성화

- 관련 이슈: #309
- 작업일: 2026-12-28
- 브랜치: feature/309-battle-runner

## 1. 구축 환경

| 항목 | 설정 |
|---|---|
| S3 | playmate-python-runner-prod |
| CloudFront | d3taaps2ycgur2.cloudfront.net |
| 애플리케이션 | d6oimxkex2dki.cloudfront.net |
| 실행 환경 | Pyodide, Web Worker |
| 배포 파일 | 8개, 약 12.9MB |
| S3 접근 정책 | Private, OAC |
| 전송 프로토콜 | HTTPS |

## 2. 보안 정책

- 애플리케이션과 Runner Origin 분리
- CSP 기반 외부 리소스 접근 제한
- 허용된 부모 페이지 Origin 검증
- Worker 하위 Worker 생성 차단
- WASM MIME Type 검증
- Cache-Control: no-store
- X-Content-Type-Options: nosniff

## 3. 운영 베타 활성화 정책

- 기본 상태 비활성화
- 지정 회원 2~12명만 참여 허용
- REST API 및 WebSocket 접근 권한 검증
- Redis 연결 실패 시 코딩 배틀만 비활성화
- 운영 환경 XP 지급 차단
- GitHub Actions 빌드 환경 변수 연동

## 4. 환경 변수

Backend:
- PLAYMATE_BATTLE_ENABLED=0
- PLAYMATE_BATTLE_BETA_MEMBERS
- PLAYMATE_BATTLE_REDIS_URL

Frontend:
- VITE_CODING_BATTLE_LIVE=0
- VITE_CODING_BATTLE_RUNNER_ORIGIN

## 5. 운영 검증 결과

- Runner 정적 파일 HTTPS 접근: 8/8 PASS
- CSP 보안 헤더: PASS
- WASM MIME Type: PASS
- 실제 PLAYMATE 웹사이트 Runner 연결: PASS
- 실제 Python 실행 결과 42 출력: PASS

## 6. 운영 활성화 전 잔여 작업

- 운영 DB 마이그레이션 검증
- 운영 문제 데이터 확인
- CloudFront Origin HTTPS 검증
- 테스트 회원 등록
- 실제 WebSocket 연결 검증
- 1:1 매칭 및 제출 테스트
- 동시 접속 부하 검증
- 브라우저 채점 신뢰성 검토

## 7. 롤백

- 백엔드 활성화 플래그를 0으로 변경
- 백엔드 서비스 재시작 및 상태 검증
- 프론트엔드 Live 플래그를 0으로 변경
- 프론트엔드 재배포
- 진행 중인 경기 및 DB 데이터 확인

운영 베타 종료 시 Redis 및 S3를 임의 삭제하지 않는다.

## 8. 비용

- 기존 EC2 및 Redis 재사용
- Python Runner 전용 S3 추가
- Python Runner 전용 CloudFront Free Plan 사용
- 별도 Python 실행 서버 생성 없음

실제 사용량에 따른 비용은 별도로 모니터링한다.
