# PLAYMATE 웹 알림 프론트엔드 (#233)

## 1. 구현 개요

- 기존 헤더 알림 버튼 활성화
- 미확인 알림 숫자 배지 (최대 99+)
- 댓글 및 좋아요 카테고리 분리
- 미확인 알림 강조 표시
- 개별 읽음 및 전체 읽음 처리
- Cursor 기반 페이지네이션
- 알림 클릭 시 게시글 및 댓글 이동
- 대상 댓글 강조 및 스크롤
- 동일 게시글 알림 클릭 시 최신 데이터 재조회
- 모바일 및 다크 모드 대응
- 신규 npm 의존성 없음

## 2. 프론트엔드 아키텍처

Header
  -> NotificationPanel
  -> useNotifications
  -> notificationState
  -> notificationApi
  -> notificationApiCore
  -> apiClient
  -> FastAPI
  -> PostgreSQL

기존 React, React Router, Vite 및 공통 API Client를 재사용한다.

## 3. API 연동

| Method | Endpoint |
|---|---|
| GET | /api/notifications |
| GET | /api/notifications/unread-count |
| PATCH | /api/notifications/{notification_id}/read |
| PATCH | /api/notifications/read-all |

## 4. 상태 관리 및 요청 최적화

- 로그인 후 미확인 알림 개수 조회
- 알림 패널을 열 때 목록 조회
- 선택한 카테고리만 조회
- 60초 간격 미확인 개수 갱신
- 비활성 브라우저 탭에서는 주기적 조회 중단
- AbortController 기반 요청 취소
- 이전 요청 응답 무효화
- 중복 요청 및 읽음 처리 방지
- 로그아웃 및 세션 만료 시 개인정보 상태 초기화
- 읽음 처리 후 서버 데이터 재조회

## 5. 알림 이동 정책

게시글 알림:
    /board/{boardId}/posts/{postId}

댓글 알림:
    /board/{boardId}/posts/{postId}#comment-{commentId}

알림을 통해 동일 게시글로 이동하면 최신 게시글과 댓글을 재조회한다.
대상 댓글이 삭제되었거나 존재하지 않으면 댓글 영역에서 안내한다.

## 6. 보안

- 기존 세션 쿠키 인증 재사용
- 프론트엔드에서 수신자 ID를 지정하지 않음
- 안전한 정수 범위의 ID만 허용
- 외부 URL 이동 차단
- 알림 본문 일반 텍스트 렌더링
- 회원별 독립 상태 관리
- 알림 데이터 영구 저장 및 브라우저 저장소 사용 없음

## 7. 최종 검증 결과 (2026-12-10)

| Test | Result |
|---|---|
| Notification API unit tests | 10 PASS |
| Notification state unit tests | 15 PASS |
| Notification presentation tests | 4 PASS |
| Comment target and refresh tests | 9 PASS |
| Full frontend regression | 84 PASS |
| Vite production build | PASS |
| FastAPI + PostgreSQL + session auth | PASS |
| Browser notification interaction | PASS (user confirmation) |

전체 프론트엔드 회귀 테스트에는 알림 관련 단위 테스트가 포함된다.
단계별 테스트 결과를 중복 합산하지 않는다.

## 8. 테스트 환경

- 실제 #233 프론트엔드 빌드
- #232 알림 Router / Service / Repository
- 실제 세션 인증 함수
- 테스트용 로그인 및 게시판 응답
- 임시 PostgreSQL 18 Docker 컨테이너
- 공유 DB 및 운영 AWS 미사용
- 테스트 종료 후 임시 컨테이너 및 파일 제거

## 9. 알려진 제한 및 후속 검증

- Vite 500 kB 초과 번들 경고 존재
- 실제 Discord OAuth 및 전체 게시판 API 통합 검증은 #234에서 수행
- 모바일, 다크 모드 및 접근성 세부 검증
- 신규 알림 갱신 및 동일 게시글 이동 추가 검증
- CloudFront 캐시 및 사용자별 데이터 격리 검증
- 운영 배포 및 롤백 검증

## 10. 변경 범위

- 데이터베이스 마이그레이션 없음
- npm 의존성 변경 없음
- 백엔드 소스 변경 없음
- AWS 인프라 변경 없음
- 기존 프로필 및 출석체크 기능 유지
