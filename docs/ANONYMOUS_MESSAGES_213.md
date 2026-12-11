# 익명 쪽지 (#213)

게시판 게시글·댓글 작성자에게 서비스 안에서 익명으로 쪽지를 보내고, **같은 글/댓글에서 시작한 대화는 하나의 채팅형 대화방**에서 이어 가는 기능이다.
받는 사람은 **게시글/댓글 ID로 서버가 결정**한다. API·화면 어디에도 상대방의 회원 ID·닉네임·Discord 정보가 나가지 않는다.

> 마이그레이션 번호: 처음에는 069·070으로 만들었으나, develop에 `069_board_soft_delete.sql`·`070_comment_likes.sql`이 먼저 머지되어
> **071(익명 쪽지) → 072(차단·신고) → 073(대화방)**으로 번호만 바꿨다(내용 변경 없음). 이 문서의 예전 측정 기록에서 말하는 "069·070"은 지금의 071·072다.

## 1. 범위

| 구분 | 이번 이슈 | 후속 |
|---|---|---|
| 대상 | 일반 게시판(`post_type='BOARD'`) 게시글·댓글 | 취업 게시판·모임 댓글 |
| 쪽지 | 글/댓글에서 첫 쪽지 발송, **대화방 목록, 채팅형 대화방(답장·이전 메시지·새 메시지 polling), 읽음 처리, 미읽음 개수** | 메시지 삭제·보관, 이미지 첨부 |
| 악용 방지 | 서버 길이 검증, DB CHECK, **발송 빈도 3단계 제한(5절)**, 중복 발송 방지, 권한 검증, **대화방 단위 차단·해제**, 게시글·댓글·쪽지 공통 신고, 관리자 검토 | 신고 누적 자동 제재, 수신 거부 설정 |
| 실시간성 | 열려 있는 대화방만 12초 polling(화면이 숨겨지면 멈춤), 헤더 Badge는 포커스·5분 주기 | WebSocket/SSE(인프라 추가가 필요해 이번 범위 아님) |

## 2. DB

### 2-1. 071 — `anonymous_messages` (쪽지 한 건)

`034`의 `dm_conversations/dm_messages`는 두 회원의 **실명 1:1 대화방**(회원 쌍당 1개)이라 재사용하지 않았다.
회원 쌍으로 묶으면 서로 다른 익명 글의 작성자가 같은 사람임이 드러나고, 메시지별 읽음 상태와 발송 기준 글을 담을 수 없다. 034 테이블은 수정하지 않는다.

| 컬럼 | 타입 | NULL | 설명 |
|---|---|---|---|
| message_id | BIGINT IDENTITY | N | PK. 대화방 안의 정렬·커서 기준 |
| conversation_id | BIGINT FK anonymous_conversations ON DELETE CASCADE | N | **073에서 추가** |
| sender_member_id / receiver_member_id | BIGINT FK members ON DELETE CASCADE | N | 실제 발신자·수신자(응답에 노출 안 함) |
| source_type | VARCHAR(10) `POST`/`COMMENT` | N | 발송 기준 |
| source_post_id / source_comment_id | BIGINT FK ON DELETE SET NULL | Y | 기준 게시글·댓글 |
| client_message_id | UUID | N | 재전송 중복 방지 키, UNIQUE(sender, key) |
| body | TEXT, 1~1000자, 공백만 불가(CHECK) | N | 본문 |
| created_at | TIMESTAMPTZ | N | 발송 시각 |
| read_at | TIMESTAMPTZ | Y | 수신자가 **처음** 읽은 시각 |
| hidden_for_receiver | BOOLEAN DEFAULT FALSE | N | **072**. 차단 관계에서 보낸 메시지를 수신자에게 숨김 |

- `CHECK (sender <> receiver)`로 자기 자신에게 발송 불가를 DB에서도 보장한다.
- 회원 탈퇴는 soft delete(`member_status='WITHDRAWN'`)라 쪽지는 남는다. 탈퇴한 상대에게는 새 메시지를 보낼 수 없다.

### 2-2. 072 — 차단·신고

| 대상 | 변경 | 이유 |
|---|---|---|
| `member_blocks`(034, 재사용) | `block_id` IDENTITY + UNIQUE, `source_message_id` FK | 회원 쌍 차단. **실제 발송 제한은 계속 이 표로 한다** |
| `anonymous_messages` | `hidden_for_receiver` | 조용한 차단(7-2) |
| `content_reports`(신규) | 댓글·쪽지 신고, 신고 시점 스냅샷, UNIQUE(대상, 신고자) | 원문이 지워져도 검토 가능, 중복 신고 방지 |
| `post_reactions_reason_check` | 사유 `SEXUAL`, `INAPPROPRIATE` 추가 | 신고 사유 6종 통일 |

### 2-3. 073 — 대화방 (`database/sql/073_anonymous_conversations.sql`)

**`anonymous_conversations`** — "누가(starter) 어떤 글/댓글(source)의 작성자(recipient)에게 시작한 대화"가 한 행이다.

| 컬럼 | 설명 |
|---|---|
| conversation_id | PK |
| starter_member_id | 처음 `쪽지` 버튼을 누른 회원 |
| recipient_member_id | 그 글/댓글의 작성자 |
| source_type, source_id | 문맥 키. POST면 post_id, COMMENT면 comment_id. 원문이 실제 삭제돼도 키가 남도록 FK 없음 |
| source_post_id, source_comment_id | 제목 표시·원문 이동용(FK, 원문 실제 삭제 시 NULL) |
| starter_last_message_id, recipient_last_message_id | **참여자별로 "내가 볼 수 있는 마지막 메시지"**. 목록 정렬·미리보기 기준 |
| created_at | 생성 시각(새 대화 시작 빈도 제한에 사용) |

- `UNIQUE (starter, recipient, source_type, source_id)`: 같은 문맥의 대화방이 두 개 생기지 않는다(동시 첫 발송 포함).
- `CHECK (starter <> recipient)`, `CHECK (source_type IN ('POST','COMMENT'))`
- `*_last_message_id`는 메시지 저장과 같은 트랜잭션에서 `GREATEST(기존값, 새 ID)`로 갱신한다. 동시에 답장이 와도 값이 뒤로 가지 않는다.
  차단 중 도착해 수신자에게 숨긴 메시지는 **수신자 쪽 값을 바꾸지 않는다** → 숨긴 메시지 때문에 목록 순서가 바뀌어 차단 사실이 드러나는 일이 없다.

**`anonymous_conversation_blocks`** — 어느 대화방에서 차단했는지 기록한다. PK `(conversation_id, blocker_member_id)`.
실제 발송 제한은 `member_blocks`(회원 쌍)로 한다. 대화방별 기록이 없으면 B와의 **다른** 대화방 화면에도 "차단됨"이 떠서 두 대화 상대가 같은 사람임이 드러난다.

**기존 데이터 이전**(데이터 삭제 없음):
1. 출처가 분명한 쪽지는 `(보낸 사람, 받은 사람, 출처 유형, 출처 ID)`가 같으면 한 대화방으로 묶는다.
2. 출처가 지워져 알 수 없는 쪽지는 추측해서 합치지 않고 **쪽지마다 별도 대화방**을 만든다(source_id NULL — UNIQUE에서 NULL끼리는 서로 다름).
3. `conversation_id`를 NOT NULL로 바꾼다.
4. 참여자별 마지막 메시지 ID를 계산한다(내가 보낸 것 + 나에게 숨기지 않은 받은 것).
5. 072의 쪽지 기준 차단(`member_blocks.source_message_id`)을 그 쪽지의 대화방 차단으로 옮긴다(`member_blocks` 행은 그대로).

**인덱스**

| 인덱스 | 쿼리 |
|---|---|
| `anonymous_messages (conversation_id, message_id DESC)` | 대화방 최신 30건, 이전 메시지(before_id), 새 메시지(after_id), 답장 전 연속 발송 수 |
| `anonymous_messages (receiver_member_id, conversation_id) WHERE read_at IS NULL AND NOT hidden_for_receiver` | 전체 미읽음 수(앞 컬럼), 대화방별 미읽음 수, 읽음 처리 — 하나로 처리 |
| `anonymous_conversations (starter_member_id, starter_last_message_id DESC) WHERE … IS NOT NULL`, recipient 쪽 동일 | 내 대화방 목록(역할별 최신순) |
| `anonymous_conversations (starter_member_id, conversation_id DESC)` | 새 대화 시작 빈도 제한 |
| `anonymous_conversations (source_post_id)`, `(source_comment_id)` 부분 인덱스 | 원문 실제 삭제 시 FK 확인 |
| `anonymous_conversation_blocks (blocker_member_id, blocked_member_id)` | 차단 목록, "같은 상대의 다른 대화방 차단이 남았는지" |
| 제거: 072의 `idx_anonymous_messages_receiver_visible`, `idx_anonymous_messages_receiver_unread_visible` | 받은/보낸 쪽지함 API를 없애 쓰지 않게 됨(롤백 시 다시 생성) |

### 2-4. 적용·롤백

```powershell
# 로컬 테스트 DB 전용 예시 (docker 컨테이너 playmate-msg-test)
docker cp database/sql/073_anonymous_conversations.sql playmate-msg-test:/tmp/073.sql
docker exec playmate-msg-test psql -v ON_ERROR_STOP=1 -U postgres -d playmate_msg_test -f /tmp/073.sql
```

- **적용 순서: 071 → 072 → 073 → 백엔드 배포.** 모두 재실행 안전(`IF NOT EXISTS`, `ON CONFLICT DO NOTHING`, 이전된 행 재처리 안 함).
- 로컬 Docker DB(073 미적용 복제본, 쪽지 20,051건)의 일회용 사본에서 073 2회 적용(멱등) → 롤백 → 재적용을 확인했다.
  각 단계에서 쪽지 수·숨김 수·읽음 수·본문 해시가 처음과 같았고, 대화방 1,208개·`conversation_id` NULL 0건, 롤백 후 표·컬럼 제거와 072 인덱스 복원을 확인했다.
  072 쪽지 기준 차단 1건을 넣은 사본에서 그 쪽지의 대화방 차단으로 옮겨지고 `member_blocks` 행이 남는 것도 확인했다. 사본은 확인 후 삭제했다.
  통합 테스트 `test_every_message_belongs_to_a_matching_conversation`은 모든 쪽지의 대화방이 참여자·출처와 맞는지 검사한다.
- 공용 개발 DB·운영(RDS)에는 적용하지 않았다. DB 담당자와 협의 후 백업 → 적용 → `/health/schema` 확인 → 백엔드 배포 순서로 진행한다.
- 073이 없으면 `/health/schema`에 **경고(073)**가 뜨고 쪽지 API만 503, 다른 기능은 그대로 동작한다.
- 롤백: `073_anonymous_conversations_rollback.sql` — **쪽지는 지우지 않는다.** `conversation_id` 컬럼과 대화방·대화방 차단 표만 제거하고 072 인덱스를 다시 만든다.
  `member_blocks`(회원 쌍 차단)는 남는다. 실행 전 `pg_dump -t public.anonymous_conversations -t public.anonymous_conversation_blocks`로 백업한다.

## 3. 대화방 동작

### 3-1. 대화방 생성·재사용 기준

| 상황 | 결과 |
|---|---|
| B가 A의 글 P1에서 처음 `쪽지` | 새 대화방 (B, A, POST, P1) |
| B가 P1에서 다시 `쪽지` | **같은 대화방**에 메시지 추가 |
| B가 A의 다른 글 P2 / A의 댓글 C1에서 `쪽지` | 각각 **다른 대화방** |
| A가 B의 글에서 `쪽지` | (A, B, …) — B가 시작한 대화방과 별개 |
| 대화방 안에서 답장 | 원문에 다시 가지 않고 같은 대화방에 추가. 원문이 삭제돼도 대화는 이어진다 |

회원 쌍으로 합치지 않는 이유: B가 A의 익명 글 두 개에 쪽지를 보냈는데 한 방으로 합쳐지면 "두 익명 글의 작성자가 같은 사람"임을 B가 알게 된다.

### 3-2. 읽음 처리

- 화면에 실제로 그린 마지막 메시지 ID를 보낸다: `PATCH /conversations/{id}/read {last_message_id}`.
- 서버는 `receiver = 나 AND conversation_id = 방 AND message_id <= last_message_id AND read_at IS NULL`만 읽음으로 바꾼다.
  화면을 그린 뒤 도착한 메시지가 함께 읽음 처리되지 않는다. 최초 `read_at`은 바뀌지 않는다.
- 응답으로 대화방 미읽음 수와 전체 미읽음 수(최대 100, `capped`)를 돌려주어 헤더 Badge를 추가 요청 없이 갱신한다.
- 상대에게 읽음 여부를 공개하지 않는다(기존 정책 유지).

### 3-3. 새 메시지 확인(polling)

- 대화방을 열어 둔 동안에만 `GET /conversations/{id}/messages?after_id=마지막ID`를 12초마다 보낸다. 새 메시지가 없으면 빈 배열(PK 범위 스캔 0.03ms).
- 실패하면 간격을 두 배씩 늘려 최대 60초, 성공하면 12초로 복귀. 탭이 숨겨지면 멈추고, 다시 보이거나 창에 포커스가 오면 즉시 1회 확인한다.
- 한 번에 100건까지만 돌려준다. 그보다 많으면 `reset: true` → 화면이 최신 30건을 다시 불러온다.
- 대화방을 나가면 polling을 멈춘다. 목록 화면은 polling하지 않고, 창 포커스·목록 복귀 시(최소 간격 제한) 새로 불러온다.

## 4. API (`backend/app/routers/messages.py`, 모두 로그인 필요)

| 기능 | Method · Endpoint | 요청 | 응답 | 상태 코드 |
|---|---|---|---|---|
| 글/댓글에서 첫 쪽지 | `POST /api/messages` | `{source_type, source_id, body(1~1000), client_message_id: UUID}` | `{id, created_at, conversation_id}` | 201, 400(자기 자신), 401, 403(이 대화방에서 내가 차단함·게시판 권한 없음), 404(대상 없음·삭제·탈퇴), 422, 429 |
| 대화방 목록 | `GET /api/messages/conversations?before_id=` | — | `{items:[{id, source_type, source_title, preview, last_message_at, last_is_mine, unread_count}], next_cursor}` (20건) | 200, 401, 422 |
| 대화방 정보 | `GET /api/messages/conversations/{id}` | — | `{id, source_type, source_title, source_board_id, source_post_id, blocked_by_me}` | 200, 401, 404 |
| 메시지 | `GET /api/messages/conversations/{id}/messages?before_id=\|after_id=` | 둘 중 하나만 | `{items:[{id, body, created_at, is_mine}], has_more, reset}` (최신 30건 / 이전 30건 / 이후 100건) | 200, 401, 404, 422 |
| 답장 | `POST /api/messages/conversations/{id}/messages` | `{body, client_message_id}` | `{id, body, created_at, is_mine, conversation_id}` | 201, 401, 403(내가 차단함), 404(참여자 아님·상대 탈퇴), 409(다른 대화방에서 쓴 키), 422, 429 |
| 읽음 | `PATCH /api/messages/conversations/{id}/read` | `{last_message_id}` | `{conversation_id, unread_count, total_unread_count, capped}` | 200, 401, 404, 422 |
| 미읽음 수 | `GET /api/messages/unread-count` | — | `{unread_count, capped}` | 200, 401 |
| 차단 | `POST /api/messages/conversations/{id}/block` | 없음 | `{blocked: true}` | 200(중복도 200), 401, 404 |
| 차단 해제 | `DELETE /api/messages/conversations/{id}/block` | — | 없음 | 204, 401, 404(이 방에서 내가 건 차단 없음) |
| 차단 목록 | `GET /api/messages/blocks` | — | `{items:[{conversation_id, created_at, source_type, source_title}]}` (최대 100) | 200, 401 |

**삭제한 API**(화면이 모두 대화방 API로 바뀜): `GET /inbox`, `GET /sent`, `GET /{message_id}`, `PATCH /{message_id}/read`,
`POST /{message_id}/block`, `DELETE /blocks/{block_id}`. 신고 API(`POST /api/reports`, target_type `MESSAGE` + 쪽지 ID)는 그대로다.

- 참여자가 아니면 대화방이 존재하는지도 알리지 않고 404. 모든 조회 SQL의 `WHERE`에 현재 회원 조건이 있다.
- `response_model`로 필드를 제한한다. 대화방 응답에는 `is_mine`만 있고 상대 식별 정보는 없다.
- GET은 데이터를 바꾸지 않는다. 읽음 처리는 별도 PATCH다.

## 5. 발송 빈도 제한 (정책 변경)

`shared/messagePolicy.json`의 `sendLimits` — 프론트·백엔드가 같은 파일을 읽는다.

| 제한 | 값 | 적용 대상 | 이유 |
|---|---|---|---|
| 전체 | 1시간 60건, 1일 300건 | 모든 메시지(첫 쪽지 + 답장) | 계정 단위 도배 방지 |
| 새 대화 시작 | 1시간 10개, 1일 50개 | 새 대화방을 여는 첫 쪽지만 | 낯선 작성자에게 무더기로 보내는 스팸 방지. 예전 "1시간 10건·1일 50건" 기준을 그대로 옮김 |
| 답장 전 연속 발송 | 대화방당 5건 | 같은 방에서 상대가 답하기 전 내가 보낸 수 | 한 사람에게 일방적으로 몰아 보내기 방지. 상대가 답하면 다시 셈 |

**바뀐 점과 이유**: 예전 제한(1시간 10건, 1일 50건, 같은 글·댓글 1일 3건)은 "쪽지 한 통"을 기준으로 만든 값이라 채팅으로 대화하면 몇 번 주고받다가 막힌다.
그래서 스팸의 핵심인 **새 상대에게 말 걸기**는 예전 기준을 그대로 유지하고, 이미 시작한 대화의 답장은 전체 한도와 "답장 전 5건"으로 막는다.
"같은 글 1일 3건" 제한은 "답장 전 5건"으로 대체했다(같은 글의 대화는 같은 대화방이므로).
수신자 기준 제한은 두지 않는다. 오류 메시지로 "익명 글 여러 개가 같은 사람의 글"임을 추측할 수 있게 되기 때문이다.

처리 순서(한 트랜잭션): 발신자 advisory lock → 같은 `client_message_id`면 기존 결과 반환 → 대상·권한 확인 → 전체 제한 →
(새 대화방이면) 새 대화 제한 후 생성 / (기존 방이면) 내 차단 확인·답장 전 제한 → 차단 관계 확인 → 저장 → 대화방 마지막 메시지 갱신.

## 6. 프론트엔드

| 파일 | 역할 |
|---|---|
| `pages/message/MessagesPage.jsx` | `/messages`(목록), `/messages/:id`(대화방), `/messages/blocks`(차단 관리). PC는 목록·대화방 2단, ≤768px는 한 화면씩 |
| `components/message/ConversationList.jsx` | 대화방 행(익명 아바타, 글 제목, 미리보기, 시간, 미읽음 수). `memo`, 스켈레톤·빈 화면·오류·이전 대화 더 보기 |
| `components/message/ChatRoom.jsx` | 머리글(뒤로, 글 제목, ⋯ 메뉴: 원본 게시글 보기·차단/해제·신고 안내), 메시지 영역, polling, 스크롤, 읽음 처리, 이전 메시지 |
| `components/message/ChatComposer.jsx` | 자동 높이 입력창(최대 132px), Enter 전송·Shift+Enter 줄바꿈·한글 조합 중 Enter 무시, 중복 전송 방지, 실패 시 입력 유지·같은 키로 재시도, 800자부터 글자 수 |
| `components/message/AnonymousAvatar.jsx` | 익명 프로필 아이콘 |
| `components/message/MessageComposeModal.jsx` | 글/댓글에서 첫 쪽지. 발송 후 "대화방으로 이동" |
| `utils/messages.js` | 경로 파싱, 메시지 병합, 날짜 구분선·연속 메시지 묶기, 시간 표시, polling 스케줄러(`createPoller`) 등 순수 함수(`node --test`) |
| `services/messageApi.js` | 대화방 API |
| `hooks/useUnreadMessageCount.js` | 헤더 Badge(로그인 1회, 포커스 1분 제한, 5분 주기, 읽음 응답으로 즉시 갱신) |

- 내 메시지는 오른쪽(강조색), 상대는 왼쪽(익명 아바타). 같은 사람이 같은 분에 보낸 연속 메시지는 아바타·시간을 마지막 것에만 표시한다. 날짜가 바뀌면 구분선을 넣는다.
- 스크롤: 처음·내가 보냄 → 맨 아래. 새 메시지가 왔을 때 아래 근처면 맨 아래, 위를 보고 있으면 위치 유지 + "새 메시지 ↓" 버튼. 이전 메시지를 불러와도 보던 위치 유지.
- 모바일: `visualViewport`로 키보드가 올라온 높이에 맞추고, 입력창을 화면 아래에 고정한다. 320/375/430px에서 가로 넘침 없음.
- 본문은 React 텍스트 노드로만 렌더링(`white-space: pre-wrap`, 긴 URL 줄바꿈).

## 7. 보안·익명성

- **수신자 조작**: 요청에 회원 ID 필드가 없고(`extra="forbid"`) 서버가 글/댓글 작성자·대화방 상대를 직접 찾는다.
- **IDOR**: 대화방 조회·메시지·답장·읽음·차단 SQL에 "내가 starter 또는 recipient" 조건. 제3자는 404(존재 여부 비공개).
- **SQL Injection**: 값은 모두 바인딩 파라미터. 문자열 조립은 코드 상수뿐.
- **XSS**: 본문은 텍스트로만 렌더링. **CSRF**: 기존 세션 쿠키 `SameSite=Lax` + JSON 본문(기존 API와 같은 수준).
- **로그**: 메시지 본문을 기록하지 않는다. DB 오류는 기존 공통 503 처리.

### 7-1. 차단

- 대화방 ⋯ → `사용자 차단` → 확인 모달 → `POST /conversations/{id}/block`. 서버가 상대를 찾아 `member_blocks`(회원 쌍)와 `anonymous_conversation_blocks`(이 방)에 기록한다.
  두 회원의 발송 잠금을 ID 오름차순으로 잡아, 진행 중인 발송이 끝난 뒤 차단이 확정된다(교착 없음, 통합 테스트로 확인).
- **조용한 차단(silent block)**: 차단 관계에서 상대가 보낸 메시지는 오류 없이 201을 받고 `hidden_for_receiver=TRUE`로 저장되어 나에게 보이지 않는다(목록 순서·미읽음도 안 바뀜).
  발송 실패를 알리면 상대가 여러 익명 글에 보내 보면서 "어느 글이 나를 차단한 사람의 글인지" 알아낼 수 있기 때문이다.
- 차단한 본인은 그 대화방에서 보낼 수 없다(입력창 대신 안내, API 403). **다른 대화방은 "차단됨"으로 표시하지 않는다**(같은 상대임이 드러나므로). 그 방에서 보내면 성공처럼 보이지만 상대에게는 숨겨진다.
- 해제는 대화방 메뉴나 `차단 관리`에서 방 단위로 한다. 같은 상대를 다른 방에서도 차단했다면 **모든 방의 차단을 풀어야** 회원 쌍 차단이 풀린다. 차단 중 숨긴 메시지는 해제 후에도 숨김.
- 남은 추론 한계: 같은 상대의 두 대화방에서 각각 차단하면 내 쪽에서 "한 방을 해제해도 다른 방 상대의 메시지가 여전히 안 온다"는 점으로 같은 사람임을 짐작할 수 있다(차단한 본인만 알 수 있는 정보).

### 7-2. 신고

- 대화방 ⋯ → `신고하기` → 상대 메시지를 길게 누르거나 메시지 옆 `신고`를 누르는 방법을 안내한다 → 공통 신고 모달 → `POST /api/reports {target_type: "MESSAGE", target_id: 메시지 ID}`.
  내가 받은(숨김 아닌) 메시지만 신고할 수 있다. 중복 신고는 409 → 모달에 "이미 신고한 쪽지입니다."
- 사유 6종, 상세 500자, 하루 20건, 신고 시점 본문 스냅샷, 관리자 검토는 072 그대로.

## 8. 성능 (모두 로컬 측정)

> **측정 환경: 로컬 PC + 로컬 Docker PostgreSQL 16.** 원격 RDS·공용 개발 DB·운영 환경에서는 측정하지 않았다. 원격 DB에서는 네트워크 왕복이 더해져 절대값이 다르다.

### 8-1. 대화방 구조(073) 전/후

- **전**: 대화방 작업 직전 백엔드 스냅샷(코드 수정 없음) + 073을 적용하지 않은 DB 복제본(`playmate_msg_preconv`)
- **후**: 현재 백엔드 + 073 적용 DB(`playmate_msg_test`). 두 DB는 같은 시드에서 복제(쪽지 약 2만 건, 측정 회원 A는 받은 쪽지 601건·미읽음 150건·상대 201명, 메시지 40건짜리 대화방 1개).
- 같은 사용자 작업끼리 비교한다(예: 예전 "받은 쪽지함" ↔ 지금 "대화방 목록"). 조회: 엔드포인트마다 두 서버를 번갈아 **워밍업 20회 + 200회 × 3라운드(600회)**.
  발송: 발신자 60명 × 글 3개, 앞 10회 제외(170회). 측정 데이터는 측정 후 모두 삭제했다(남은 측정 메시지·빈 대화방 0건 확인).

| 작업 | 이전 API | 이후 API | 이전 평균 / 중앙값 / p95 (ms) | 이후 평균 / 중앙값 / p95 (ms) |
|---|---|---|---|---|
| 목록 첫 화면 | `GET /inbox` | `GET /conversations` | 6.55 / 6.41 / 8.15 | 8.08 / 7.66 / 10.57 |
| 목록 다음 페이지 | `GET /inbox?before_id` | `GET /conversations?before_id` | 7.22 / 6.75 / 10.40 | 8.09 / 7.79 / 10.53 |
| 미읽음 수(헤더) | `GET /unread-count` | 같음 | 5.85 / 5.40 / 8.24 | 5.76 / 5.43 / 7.86 |
| 대화 보기 | `GET /{id}`(쪽지 1건) | `GET /conversations/{id}/messages`(30건) | 6.42 / 6.07 / 8.42 | 8.02 / 7.63 / 10.74 |
| 읽음 처리(반복) | `PATCH /{id}/read` | `PATCH /conversations/{id}/read` | 8.71 / 8.29 / 10.48 | 10.12 / 9.65 / 13.38 |
| 발송(새 대화방 생성) | `POST /api/messages` | 같음 | 17.89 / 17.05 / 22.14 | 22.40 / 21.02 / 30.11 |
| 발송(같은 대화방 재사용) | `POST /api/messages` | 같음 | 17.43 / 16.80 / 21.25 | 21.24 / 20.30 / 26.10 |
| 대화방 정보 | — | `GET /conversations/{id}` | N/A | 8.70 / 8.29 / 11.32 |
| 새 메시지 확인(polling) | — | `GET …/messages?after_id` | N/A | 7.03 / 6.65 / 8.77 |
| 이전 메시지 | — | `GET …/messages?before_id` | N/A | 8.57 / 7.86 / 11.29 |
| 답장 | — | `POST /conversations/{id}/messages` | N/A | 21.74 / 20.59 / 29.09 |
| 차단 | `POST /{id}/block` | `POST /conversations/{id}/block` | (이번에 측정 안 함) | 16.68 / 14.56 / 28.10 |
| 차단 목록(1건) | `GET /blocks` | 같음 | (이번에 측정 안 함) | 6.58 / 6.21 / 8.86 |
| 차단 해제 | `DELETE /blocks/{id}` | `DELETE /conversations/{id}/block` | (이번에 측정 안 함) | 16.46 / 13.95 / 27.31 |

해석:
- **목록 +1.5ms**: 예전 받은함은 쪽지 20건만 읽었지만, 대화방 목록은 내가 시작한 방과 받은 방을 합쳐 정렬하고 방마다 마지막 메시지·글 제목·미읽음 수를 붙인다.
  DB 실행 시간은 0.52ms이고 나머지는 응답 항목이 늘어난 직렬화 비용이다.
- **대화 보기 +1.6ms**: 예전은 1건, 지금은 30건을 돌려준다. 대화방 한 번 열기는 정보 + 메시지 2요청(약 16.7ms)이지만, 예전처럼 쪽지마다 상세를 열 필요가 없다.
- **발송 +3.8~4.5ms**: 대화방 찾기·생성, 새 대화/답장 전 제한 집계, 대화방 마지막 메시지 갱신(UPDATE 1회)이 늘었다. 각 쿼리는 0.02~0.42ms(아래 8-2)이고 나머지는 왕복 횟수 증가분이다.
- 미읽음 수는 변화 없음(인덱스 하나로 처리). polling 1회는 7ms이고, 12초마다 열린 대화방 1개만 요청한다.

### 8-2. 실행 계획(EXPLAIN ANALYZE, 로컬 `playmate_msg_test`)

저장소 함수가 실제로 보내는 SQL·파라미터를 그대로 `EXPLAIN (ANALYZE, BUFFERS)`로 실행했다(한 트랜잭션, 마지막에 ROLLBACK). 16개 모두 1ms 미만.

| 쿼리 | 주요 계획 | 실행 시간 |
|---|---|---|
| 대화방 목록 첫/다음 페이지 | starter·recipient 최신순 인덱스 → 마지막 메시지·글 제목 PK 조회 21회 → 미읽음 Index Only Scan | 0.52 / 0.48ms |
| 대화방 최신 30건 / 이전 메시지 | `idx_anonymous_messages_conversation` | 0.14 / 0.12ms |
| 새 메시지(after_id) | PK 범위 | 0.03ms |
| 참여자 확인 | 대화방 PK + members(208행이라 Seq Scan 선택, seqscan 끄면 PK 사용 확인) | 0.16ms |
| 전체 미읽음 / 대화방 미읽음 / 읽음 처리 | `idx_anonymous_messages_unread_by_conversation` | 0.12 / 0.07 / 0.11ms |
| 같은 문맥 대화방 찾기 | `uq_anonymous_conversations_context` | 0.05ms |
| 답장 전 연속 발송 수 | 대화방 인덱스 | 0.11ms |
| 전체 발송 빈도 / 새 대화 빈도 | 발신자 최신순 인덱스 / `idx_anonymous_conversations_starter_recent` | 0.25 / 0.06ms |
| 대화방 마지막 메시지 갱신 | 대화방 PK | 0.42ms |
| 차단 목록 / 차단 확인 | 행이 0개인 표라 Seq Scan(행이 생기면 PK·쌍 인덱스) | 0.12 / 0.02ms |

**최적화 기록**: 처음 만든 목록 쿼리는 바깥에서 `anonymous_conversations`를 다시 조인해 플래너가 전체 대화방을 Seq Scan + Hash Join했고, 글 제목 조인도 비효율적이었다(0.73ms).
안쪽 UNION ALL에서 `source_type`·`source_post_id`를 함께 꺼내고 글 제목을 상관 서브쿼리로 바꿔, 내 대화방만 인덱스로 읽고 나머지는 PK 조회만 하도록 고쳤다(0.52ms).

### 8-3. 예전 측정 기록

차단·신고(072) 추가 전/후, 익명 쪽지(071) 추가 전/후 측정에서 기존 게시판 API는 변화가 측정 잡음 범위(중앙값 차이 1ms 미만)였다.
072의 쪽지 발송 +1.08ms(차단 확인 쿼리 1회)는 위 8-1의 "이전" 값에 이미 포함되어 있다.

## 9. 테스트

| 파일 | 개수 | 내용 |
|---|---|---|
| `test_anonymous_messages_213.py` | 35 | HTTP·스키마: 401, 회원 ID 필드 거부, 길이·UUID 검증, 응답 필드 제한, 경로 우선순위, 잘못된 커서 422 |
| `test_message_blocks_reports_213.py` | 31 | 차단·신고 HTTP, 관리자 403 선확인 |
| `integration/test_postgres_anonymous_messages.py` | 20 | 실제 DB: 전체 흐름, 문맥별 대화방 분리·재사용, 댓글·익명 글 작성자, 자기 자신·탈퇴 상대, 메시지 페이지·증분, 목록 페이지, ID까지 읽음, 중복 키(다른 방이면 409), 동시 첫 발송(방 1개)·답장 전 제한, 동시 답장 GREATEST, 새 대화 제한, 시간당 제한, DB 오류 롤백, 원문 삭제 후 대화, 모든 쪽지-대화방 정합성 |
| `integration/test_postgres_message_blocks_reports.py` | 19 | 대화방 차단 흐름, 모든 방 해제 전까지 회원 쌍 차단 유지, 역방향·중복 차단, starter도 차단 가능·제3자 404, 남의 차단 해제 불가, 발송 중 차단 대기, 동시 차단 교착 없음, 신고 저장·중복·동시 중복·일일 제한·관리자 처리, 식별 정보 비노출 |
| `test_schema_check.py` | +3 | 073 표·컬럼 누락 시 경고 |
| `frontend/src/utils/messages.test.js` | 18 | 경로, 병합, 타임라인 묶기, 시간 표시, Enter 판정, polling 간격·멈춤·재개(가짜 타이머) |

**기존 테스트를 바꾼 곳과 이유**(검증 조건 완화 없음):
- "같은 글·댓글 1일 3건" 테스트 → "답장 전 5건 + 동시 첫 발송" 테스트로 교체(5절 정책 변경).
- "보낸 사람은 차단할 수 없음" → "제3자는 차단할 수 없음": 이제 대화를 시작한 사람도 대화방에서 상대를 차단할 수 있어야 하기 때문.
- 쪽지 ID 기준 차단·받은함 테스트 → 같은 검증(권한·숨김·교착·식별 정보)을 대화방 API로 다시 작성.
- `reports.test.js`의 경로 파싱 테스트 → 새 경로(`/messages/:id`, `/messages/blocks`)로 바꾸고, "blocks를 ID로 해석하지 않는다"는 원래 의도를 유지.

## 10. 최신 develop 통합 기록 (2026-12-09)

### 10-1. 통합 방식

- 기준: `71b15be`(PR #217) → 최신 `origin/develop` `3d3ea67`(PR #224). develop이 기존 기준의 직계 후손이고, develop이 바꾼 4개 파일과 쪽지 작업 파일(수정 15 + 신규 43)이 겹치지 않아
  **`git merge --ff-only`(커밋 생성 없음)**로 반영했다. Git 충돌 없음.
- 반영 전 백업(`tracked.diff` + `untracked.tar`)을 임시 worktree에 복원해 58개 파일이 같은지 확인했고, 반영 후에도 미커밋 diff가 백업과 바이트 단위로 같음을 확인했다.

| PR | 주요 변경 | 쪽지 기능 영향 | 대응 |
|---|---|---|---|
| #221 (`d271017`) | 게시글 작성자의 익명 댓글 표시 "익명(글쓴이)" → "글쓴이" (`board_repository.py`) | 없음(쪽지는 작성자 표시 이름을 쓰지 않음). 화면에서 "글쓴이" 표시와 `쪽지 \| 신고` 버튼이 함께 동작함을 확인 | 없음. 단, develop의 `test_comment_anonymous_numbering.py` 4개가 예전 문구를 기대해 **develop 자체에서 실패**(아래 10-3) |
| #218 (`3585bfe`) | 취업 뉴스 상세 간소화, 기사 링크 직접 연결 | 없음 | 없음 |
| #224 (`8fe81d8`) | 취업 뉴스 스크랩 아이콘 하트 → 북마크 | 없음 | 없음 |

인증·세션(`auth.py`), `main.py`, `schema_check.py`, DB 연결 풀, `apiClient`, `App.jsx`, `Header.jsx`, 게시글·댓글 컴포넌트, `database/sql`, 의존성 파일은 develop에서 바뀌지 않았다.

### 10-2. 마이그레이션 검증(로컬 Docker DB 전용)

- 번호: develop 최신 마이그레이션은 `070_comment_likes.sql`. 쪽지는 071·072·073 — 번호·파일명 중복 없음.
- 이름 충돌: 071~073이 정의하는 표·인덱스·제약 이름을 develop 전체 SQL에서 검색. 겹치는 것은 034의 `member_blocks`·`chk_member_blocks_no_self`·`idx_member_blocks_blocked`뿐이며, 072가 같은 정의로 `IF NOT EXISTS` 재사용하는 의도된 경우다. `dm_*` 표는 손대지 않는다.
- **신규 DB**: 빈 DB에 `database/sql` 전체를 번호 순으로 적용 → 071·072·073은 오류 없이 적용, 쪽지 표 5개·인덱스 23개와 develop의 `comment_likes`·`dm_*`가 공존.
  develop 일부 파일(031, gamezone 054~067, 068 등)은 빈 DB에서 자체 안전장치("Local Docker test DB only", 감사 선행 필요 등)로 멈추는데, 쪽지 기능과 무관한 develop 기존 전제다.
- **기존 데이터 DB**: (a) 073 미적용 복제본, (b) 073 적용된 테스트 DB의 일회용 사본에 071→072→073을 다시 적용 → 쪽지 수·숨김 수·읽음 수·본문 해시, 신고·차단·게시글 신고 수가 전후 동일,
  대화방 없는 쪽지 0, 대화방-참여자 불일치 0, 대상이 없는 쪽지 신고 0. 사본은 확인 후 삭제.

### 10-3. 테스트 비교(같은 로컬 DB, 같은 환경변수)

| 구분 | 최신 develop | 통합 후 | 신규 실패 |
|---|---|---|---|
| Backend 전체 | 1,113 pass / 4 fail / 98 skip | 1,228 pass / 4 fail / 98 skip | 0 |
| Frontend 전체(`node --test`, src) | 46 / 46 | 70 / 70 | 0 |
| Frontend build | 성공 | 성공 | — |

- 4 fail은 양쪽 모두 `test_comment_anonymous_numbering.py`의 같은 4개(#221 문구 변경 후 테스트 미갱신). 쪽지 작업은 이 파일을 건드리지 않았다.
- 98 skip은 양쪽의 skip 사유 목록이 동일(경력·모임 등 다른 기능 전용 환경변수 미설정). 쪽지·신고·schema_check 테스트는 skip 0.
- lint: 프로젝트에 ESLint·ruff 설정 없음. `git diff --check` 통과.

### 10-4. 성능 3단계 비교(로컬 PC + 로컬 Docker PostgreSQL, 같은 DB `playmate_msg_test`)

DEV = 최신 develop 원본, PRE = 동기화 전 쪽지 구현, INT = 통합본. 조회는 서버를 번갈아 3라운드 × (워밍업 20 + 200회), 쓰기는 PRE/INT만 각자 다른 대상으로 번갈아 측정(발송 170회, 답장 170회, 차단·해제 200회, 신고 55회). 측정 데이터는 측정 후 삭제했다.

| API | DEV 평균/중앙/p95 (ms) | PRE 평균/중앙/p95 | INT 평균/중앙/p95 | INT vs PRE |
|---|---|---|---|---|
| 게시판 목록 | 5.58 / 5.40 / 6.65 | 5.60 / 5.38 / 6.76 | 5.59 / 5.39 / 6.77 | -0.2% |
| 게시글 목록(31건) | 7.92 / 7.68 / 9.14 | 7.82 / 7.63 / 8.98 | 7.90 / 7.69 / 9.10 | +1.0% |
| 게시글 상세 | 6.28 / 6.12 / 7.39 | 6.30 / 6.11 / 7.32 | 6.40 / 6.15 / 7.69 | +1.6% |
| 댓글 목록 | 10.23 / 10.03 / 11.42 | 10.20 / 9.98 / 11.40 | 10.29 / 10.09 / 11.53 | +0.9% |
| 대화방 목록 | N/A | 5.15 / 5.01 / 6.07 | 5.17 / 5.01 / 6.14 | +0.4% |
| 대화방 목록 다음 페이지 | N/A | 5.36 / 5.18 / 6.31 | 5.28 / 5.15 / 6.16 | -1.5% |
| 대화방 정보 | N/A | 6.38 / 6.19 / 7.48 | 6.46 / 6.21 / 7.92 | +1.3% |
| 대화방 메시지 최신 30건 | N/A | 5.30 / 5.17 / 6.29 | 5.28 / 5.14 / 6.30 | -0.4% |
| 새 메시지 확인(polling) | N/A | 5.07 / 4.88 / 6.18 | 5.04 / 4.87 / 6.08 | -0.6% |
| 이전 메시지 | N/A | 5.56 / 5.31 / 6.88 | 5.39 / 5.25 / 6.33 | -3.1% |
| 미읽음 수 | N/A | 3.76 / 3.64 / 4.59 | 3.74 / 3.64 / 4.54 | -0.5% |
| 읽음 처리(반복) | N/A | 8.04 / 7.49 / 10.27 | 7.69 / 7.42 / 9.50 | -4.4% |
| 차단 목록 | N/A | 4.27 / 4.14 / 5.16 | 4.24 / 4.13 / 5.09 | -0.7% |
| 발송(새 대화방) | N/A | 17.64 / 17.31 / 20.77 | 17.64 / 17.36 / 20.53 | +0.0% |
| 발송(같은 대화방) | N/A | 17.19 / 16.91 / 19.96 | 17.04 / 16.68 / 19.83 | -0.9% |
| 답장 | N/A | 16.93 / 15.84 / 19.81 | 16.40 / 15.79 / 19.98 | -3.1% |
| 차단 | N/A | 11.52 / 11.13 / 13.64 | 11.50 / 11.12 / 12.99 | -0.2% |
| 차단 해제 | N/A | 10.77 / 10.45 / 12.33 | 10.82 / 10.40 / 12.44 | +0.5% |
| 댓글 신고 | N/A | 11.94 / 11.77 / 12.73 | 12.03 / 11.77 / 13.14 | +0.8% |

- 게시판 API는 DEV·PRE·INT가 ±2% 안(중앙값 차이 0.15ms 미만) — 쪽지 기능이 기존 게시판 응답을 느리게 하지 않는다.
- PRE↔INT 차이도 −4.4~+1.6%로 측정 잡음 범위다(develop 변경이 쪽지 코드 경로와 무관). 추가 최적화가 필요한 항목은 없었다.
- 실행 계획 16개를 통합본에서 다시 실행: 모두 0.45ms 미만, 인덱스 사용(8-2절과 같은 계획).
- 이전 측정(8-1절)보다 절대값이 작은 것은 측정일·PC 상태 차이다. 비교는 같은 날 같은 조건에서 번갈아 잰 이 표 안에서만 한다.

### 10-5. 통합 후 브라우저 E2E(로컬, 계정 A/B/C/관리자)

게시글 작성 → B의 게시글·댓글 쪽지(C의 익명 댓글 쪽지는 C에게만 도착) → 대화방 생성·좌우 말풍선·답장·polling 수신·자동 읽음·새로고침 유지 →
A의 대화방 차단(B의 같은 방·다른 글 우회 발송 모두 201이지만 A에게 숨김, A의 차단 방 발송 403) → 차단 관리에서 해제 후 정상 수신 →
게시글·댓글·대댓글·쪽지 신고, 중복 신고 안내, 일반 회원 관리자 API 403, 관리자 처리 완료 → C의 A/B 대화방 접근(조회·답장·읽음·차단·해제·신고) 모두 404 →
A/B/C 쪽지 API 응답·DOM에 회원 ID·닉네임·Discord 없음 → develop 신규 "글쓴이" 표시·댓글 좋아요·취업 브리핑 화면과 함께 동작 → 320/375/430px → 로그아웃 후 401·이전 대화 미노출.

남은 한계: 차단한 사람이 대화방 ID를 직접 입력하면, 차단 중 상대가 다른 글로 시작한 방(메시지가 모두 숨김이라 목록에 없음)이 "빈 대화방"으로 열린다. 숨긴 내용과 상대 정보는 보이지 않고, 차단당한 쪽에는 아무것도 드러나지 않는다.

## Codex 독립 검증 및 안정화 (2026-12-11)

이전 절의 Claude 테스트/성능 보고와 별도로 실제 재검증했습니다. 최신 origin/develop=HEAD=3d3ea67(fetch 확인), 기존 수정15+신규43 보존. commit/push/PR 없음.

- 숨김 메시지만 있어 수신자에게 보이는 메시지가 없는 대화방은 find_conversation_for_member에서 역할별 last_message_id NOT NULL을 요구하여 404 처리합니다. 기존 보이는 내역은 차단 후에도 유지됩니다.
- 같은 UUID 답장 재시도는 최초 저장 body를 반환합니다. 새 요청 본문으로 응답을 덮어쓰지 않습니다.
- 대화 목록/차단 목록 제목도 _mask_unreadable_source_titles에서 현재 게시판 권한을 일괄 재검사합니다. 원문 열람권한 상실/게시판 삭제는 source_title=null. 게시판1회 batch, 범위정책이면 회원/소속 각1회 조회로 N+1을 피합니다.
- 새 SQL/인덱스/운영환경변수 없음. 071→072→073 적용 순서 유지. 재적용 전후 메시지20064/대화1210/신고6과 별도 차단 데이터 행 해시 보존. 073 롤백은 메시지를 유지하지만 방/방별 차단 문맥은 잃을 수 있어 백업 필요합니다.
- Backend 전체: develop1100 PASS/4 FAIL/111 SKIP, 수정 전1215/4/111, 최종1218/4/111. 실패4건은 #221 관련 test_comment_anonymous_numbering.py 기대값이며 팀원 테스트를 임의로 고치지 않았습니다. 신규 PostgreSQL 기능42건 PASS. Frontend 전체70 PASS, build 성공.
- 실제 Chrome으로 게시글/댓글/대댓글 쪽지·콘텐츠 신고·쪽지 신고·관리자 상세/처리·중복신고·차단/해제·숨김방404·제3자404·일반관리자403·로그아웃401 확인.320/375/430px에서 가로 넘침/입력창 확인. 실기기·모든 지연 경쟁상태는 미검증.
- 로컬100개방/20000메시지 조회 성능은 저장소 밖 codex-performance.json, 실행계획은 codex-explain.json. 단일 순차 라운드이므로 변화율을 최적화 효과로 단정하지 않습니다. 쓰기 API/운영성능은 미측정.
- 신규 DB에서071~073은 성공했지만 전체 SQL 무조건 순차 실행은 기존031/034_035 verify 정렬/050 AFTER_DEPLOY/054~068 전환 가드 등18개에서 중단됩니다. 전제조건을 무시하고 가드를 해제하지 마세요. 전체 설치 및111 SKIP을 PASS로 보고하지 않습니다.

현재 로컬 실행은 저장소 밖 anonymous-message-213의 start-local-db.ps1 → start-local-backend.ps1 → start-local-frontend.ps1을 사용합니다. 기존 Python3.13.14 venv를 명시하고 로컬DB만 사용합니다. create-local-test-users.ps1 -Account A/B/C/ADMIN/BLOCK_A/BLOCK_B는 별도 Chrome 세션을 열며 운영 인증을 바꾸지 않습니다. 실제 상세 결과/직접 실행 가이드/PR 초안은 외부 CODEX_FINAL_REVIEW.md, LOCAL_RUN_GUIDE.md, PR_READY.md에 있습니다.
