# 웹 게시판 알림 DB 계약 (#231)

## 범위 및 기준

PostgreSQL 18, Python 3.13. 기준 커밋 `3d3ea67`. 실제 조회 DB: public BASE TABLE 61개, user_notifications 0건, notification_preferences 0건, Discord notifications 9건. 다른 환경은 별도 검증한다. 035에서 생성되고 059에서 game_badge_id가 제거된 기존 구조를 사용한다. 045, 069, 070의 게시판 구조를 따른다. 신규 테이블/컬럼/인덱스/제약조건/마이그레이션 0개. 기존 Discord 큐 및 전송 정책은 수정하지 않는다. 과거 활동은 역으로 알림을 생성하지 않는다.

## 저장 계약

| 활동 | 저장 유형 | post_id | comment_id | event_key 예시 |
|---|---|---|---|---|
| 게시글 댓글 | COMMENT | NULL | 새 댓글 | board:comment:101 |
| 댓글 답글 | REPLY | NULL | 새 답글 | board:reply:102 |
| 게시글 좋아요 | REACTION | 대상 글 | NULL | board:post-like:25:501 |
| 댓글 좋아요 | REACTION | NULL | 대상 댓글 | board:comment-like:101:501 |

발신자와 수신자는 DB 내부 회원 ID를 사용한다. 답글 수신자는 COALESCE(reply_to_comment_id, parent_comment_id)의 작성자다. 댓글 대상에서 posts를 역참조하며 대상 FK를 중복 저장하지 않는다. DM_MESSAGE, ACHIEVEMENT, SYSTEM은 기존 허용 유형으로 보존한다. 이번 UI/API는 board 이벤트 키와 유형 및 대상 조합을 제한한다. 스크랩/신고 및 모임·취업 알림을 포함하지 않는다.

## ERD (알림 관련 FK)

```mermaid
erDiagram
    members ||--o{ user_notifications : receives
    members |o--o{ user_notifications : acts
    members ||--o{ notification_preferences : configures
    posts |o--o{ user_notifications : targets
    comments |o--o{ user_notifications : targets
    posts ||--o{ comments : contains
    posts ||--o{ post_reactions : has
    comments ||--o{ comment_likes : has
    members ||--o{ post_reactions : acts
    members ||--o{ comment_likes : acts
    dm_messages |o--o{ user_notifications : future_target
    achievement_definitions |o--o{ user_notifications : future_target
```

## 데이터 및 보안 정책 (#232 구현 계약)

- 게시판 활동과 웹 알림 저장/취소는 동일 트랜잭션에서 처리한다. 기존 Discord 댓글 알림은 기존의 별도 커밋 정책을 유지한다. 좋아요 신규 삽입 여부를 기준으로 이벤트를 생성하며, 고유 인덱스에 맞춰 `ON CONFLICT (receiver_member_id, event_key) WHERE event_key IS NOT NULL DO NOTHING`으로 중복을 방지한다. 좋아요 취소는 같은 대상/발신자/수신자의 board 이벤트 키만 삭제한다. 재등록은 새 알림으로 처리한다. 동시 요청 정합성은 #232/#234에서 실제 PostgreSQL로 검증한다.
- 수신 설정은 COMMENT/REPLY/REACTION을 그대로 사용한다. 설정 행이 없으면 허용한다. 자기 자신, 탈퇴한 회원 및 접근 불가능한 콘텐츠를 대상으로 알림을 생성/노출하지 않는다. 생성 및 조회·개수 계산 시 게시판 읽기 권한과 삭제 여부를 일관되게 검사한다. 모임/취업 기능은 범위 밖이다.
- title은 신원 없는 기본 문구를 저장한다. 닉네임은 조회 시 현재 댓글의 is_anonymous 및 회원 상태를 확인한 뒤 표시한다. 익명일 때 실제 ID/닉네임/프로필을 공개하지 않는다. 좋아요는 기존 공개 정책에 따라 기본 익명으로 표시한다(별도 공개 옵션 없음). event_key와 actor_member_id는 외부 API로 내보내지 않는다.
- 댓글 미리보기는 최대 500자 일반 텍스트. 조회 시 최신 댓글에서 안전하게 생성하며 삭제/권한 상실 시 표시하지 않는다. 이번 정책에서는 body를 NULL로 저장해 불필요한 원문 복제를 피한다. 삭제된 대상의 알림을 제외하거나 정리할 때 동일 필터를 목록/개수에 적용한다. 프론트는 HTML로 삽입하지 않는다.
- 모든 읽음 변경은 인증된 receiver_member_id 범위만 허용한다. 읽음은 read_at, 숨김은 dismissed_at. 목록/개수에서 숨김·삭제·접근 불가 알림을 제외한다. 최신순 (created_at DESC, notification_id DESC) 커서 페이지네이션을 사용한다. 기존 차단 기능은 게시판에 연동되어 있지 않으므로 신규 차단 정책은 별도 결정한다.
- 기존 회원 탈퇴 처리는 논리 탈퇴를 포함하므로 FK CASCADE만 의존하지 않는다. #232에서 탈퇴 수신자 알림 정리와 탈퇴 발신자 비노출 정책을 기존 탈퇴 트랜잭션과 함께 검토한다.

## 인덱스 및 검증

기존 idx_user_notifications_list, idx_user_notifications_unread, uq_user_notifications_event를 재사용한다. 데이터가 0건인 공유 DB에서 조회 성능을 확정하지 않는다. #234에서 격리 DB에 대표 데이터와 EXPLAIN (ANALYZE, BUFFERS)을 사용해 목록/개수/권한 필터 성능을 측정하고 필요한 경우에만 인덱스를 검토한다.

`database/scripts/verify_web_notification_schema.sql`을 전체 실행한다. TOTAL PASS 및 BASE_TABLE_COUNT를 확인한다. PostgreSQL 18의 검사된 제약/인덱스 정의 표현을 기준으로 비교하므로 표현 차이로 FAIL이면 실제 정의를 검토한다(자동 수정 금지). 스키마 검증은 읽기 전용이다. DB 테이블 개수 61은 관측 기준이며 다른 정당한 변경이 있으면 별도 확인한다.

`python -m pytest backend/tests/test_web_notification_schema.py backend/tests/test_social_schema_034_035.py backend/tests/test_gamezone_consolidation_176.py -q`는 정적 계약 테스트이며 실제 DB 삽입, API, 동시성, 성능을 검증하지 않는다. 기능 코드와 배포 전 스키마 가드는 #232, 운영 검증은 #234에서 수행한다.

## 배포/롤백

develop 병합 후 main 배포 전에 #234 검증을 완료한다. #231은 검증/문서만 변경하므로 스키마 롤백이 없다. 기능 코드 롤백과 신규 웹 알림 데이터 보존/정리 정책은 #234에서 결정하며 기존 Discord 데이터는 삭제하지 않는다.
