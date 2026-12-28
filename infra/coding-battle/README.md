# 코딩 배틀 인프라

- Issue: #277
- 상태: 배포 준비
- 운영 기능: 비활성화

## 디렉터리 구성

| 경로 | 설명 |
|---|---|
| redis/ | Redis 운영 설정 및 ACL |
| nginx/ | WebSocket 프록시 설정 |
| cloudfront/ | CloudFront 경로 설정 명세 |
| config/ | 환경변수 예시 |
| scripts/ | 인프라 검증 스크립트 |

## 설정 검증

    python infra/coding-battle/scripts/preflight.py

## 주의사항

- 실제 AWS 리소스를 생성하지 않는다.
- 운영 DB를 변경하지 않는다.
- 비밀번호 및 Secret을 저장소에 등록하지 않는다.
- 기존 운영 배포 워크플로우를 유지한다.
- 운영 기능 활성화는 별도 승인 이후 진행한다.

상세 문서: docs/coding-battle/15_DEPLOYMENT_GUIDE.md
