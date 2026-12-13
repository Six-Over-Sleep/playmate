# PLAYMATE 웹 알림 API (#232)

## 1. 기술 및 구조

- Python 3.13 / FastAPI / PostgreSQL 18
- 기존 세션 인증 및 DB Connection Pool 재사용
- Repository / Service / Router / Schema 계층 분리
- 기존 user_notifications, notification_preferences 재사용
- 신규 DB 마이그레이션 없음
- 기존 Discord 알림 시스템 유지

## 2. API 명세

| Method | Endpoint | Description |
|---|---|---|
| GET | /api/notifications | 알림 목록 |
| GET | /api/notifications/unread-count | 미확인 개수 |
| PATCH | /api/notifications/{notification_id}/read | 개별 읽음 |
| PATCH | /api/notifications/read-all | 전체 읽음 |

모든 API는 로그인 세션이 필요하다.
수신자 ID는 인증된 서버 세션에서 결정한다.

### 목록 조회

GET /api/notifications?category=comment&limit=20

- category: all / comment / like
- limit: 기본 20, 최소 1, 최대 50
- cursor: 이전 응답의 next_cursor 사용
- 정렬: created_at DESC, notification_id DESC

응답 예시:

    {
      "items": [
        {
          "notification_id": 1,
          "type": "POST_COMMENT",
          "category": "comment",
          "message": "내 게시물에 익명님이 댓글을 달았습니다.",
          "preview_text": "댓글 내용",
          "board_id": 2,
          "post_id": 25,
          "comment_id": 101,
          "post_title": "게시글 제목",
          "created_at": "2026-12-10T01:30:00Z",
          "read_at": null,
          "is_read": false
        }
      ],
      "next_cursor": null
    }

### 알림 유형

| Type | Category |
|---|---|
| POST_COMMENT | comment |
| COMMENT_REPLY | comment |
| POST_LIKE | like |
| COMMENT_LIKE | like |

좋아요 알림은 익명으로 표시한다.
댓글은 현재 익명 설정을 반영한다.

### 미확인 알림 개수

GET /api/notifications/unread-count

    {"total": 5, "comment": 3, "like": 2}

### 개별 읽음 처리

PATCH /api/notifications/1/read

    {"notification_id": 1, "is_read": true}

반복 요청에도 최초 읽음 시각을 유지한다.

### 전체 읽음 처리

PATCH /api/notifications/read-all

    {"updated_count": 5}

댓글과 좋아요를 포함한 모든 열람 가능한 웹 알림을 처리한다.
개별 및 전체 읽음 API는 요청 본문이 필요하지 않다.

## 3. 프론트엔드 연동

- 로그인 세션 쿠키 유지
- 알림 버튼에 unread-count.total 표시
- 댓글/좋아요 탭에 해당 category 전달
- 알림 클릭 시 개별 읽음 처리 후 대상 게시글 이동
- comment_id가 있으면 해당 댓글 위치로 이동
- 읽음 처리 후 목록 및 미확인 개수 갱신
- next_cursor가 null이면 추가 조회 중단
- preview_text는 HTML이 아닌 일반 텍스트로 렌더링
- 오류 응답 발생 시 사용자 안내 및 재시도 제공

## 4. 보안

- 미인증 요청: HTTP 401
- 접근 불가능하거나 존재하지 않는 알림: HTTP 404
- 잘못된 입력 및 커서: HTTP 422
- 성공 응답 Cache-Control: private, no-store
- SQL 파라미터 바인딩
- 내부 actor_member_id, event_key 비노출
- 삭제된 콘텐츠 및 권한 없는 게시판 알림 제외
- 탈퇴 회원 알림 정리
- 활동과 웹 알림은 동일 DB 트랜잭션에서 처리
- 기존 Discord 알림은 별도 트랜잭션 유지

## 5. 최종 검증 결과 (2026-12-10)

| Test | Passed | Failed | Skipped |
|---|---:|---:|---:|
| Backend regression | 1161 | 0 | 20 |
| PostgreSQL notification integration | 15 | 0 | 0 |
| PostgreSQL withdrawal regression | 21 | 0 | 0 |
| Total | 1197 | 0 | 20 |

- 공유 DB 미사용
- 임시 PostgreSQL 컨테이너 제거 완료
- 기존 운영 DB 스키마 변경 없음
- 기존 StarletteDeprecationWarning 1건
- 기존 테스트의 익명 작성자 표시 계약 불일치 수정

## 6. 후속 작업

- #233: 프론트엔드 알림 UI 및 API 연동
- #234: E2E, 대량 데이터 조회 성능, 동시성 추가 검증
- 탈퇴와 신규 알림 생성의 동시 실행 시 잔존 행 검사
- 운영 배포 환경 및 CloudFront 캐시 정책 검증
- main 배포 전 전체 통합 검증
