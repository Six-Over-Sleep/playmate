# 숨은 플리 찾기

기존 홈 외계인은 항상 표시하고, 이벤트 전용 파란 플리 이미지(pli-event.png)를 10곳에 별도로 배치. 시각 크기 24px(모바일 22px), 모바일 클릭 영역 44px. 회원 1명당 1회, 스팟 1개당 전역 1회. PostgreSQL PK + UNIQUE로 동시 요청을 처리. 기존 Redis game-overview SSE 신호를 커밋 이후 발행하며 연결 장애 시 기존 30초 폴링 및 포커스 재조회로 수렴. 구글폼 링크는 승인된 클릭 응답에서만 반환. 링크 공유, 폼 미제출, 직접 API 호출 자동화까지 완전히 차단할 수 없으므로 실제 지급은 DB 당첨 회원 ID와 폼 정보를 대조.

| ID | 화면 | 위치 |
|---|---|---|
| home-insight | 홈 | 기술 스택 상단 기존 외계인 왼쪽 |
| meetup-list | 모임 전체 | 첫 줄 오른쪽 카드 하단 |
| career-reviews | 취준도감 | 화면 우측 하단 |
| study-wrong | 오답노트 | 카테고리 카드 우측 상단 |
| study-stats | 학습 통계 | 제목 오른쪽 |
| linux-lobby | Linux Quest | 터미널 아래 오른쪽 |
| shuffle-ranking | Code Shuffle 랭킹 | 나의 순위 카드 우측 |
| game-records | 게임 기록 | 첫 줄 중앙 카드 아래 우측 |
| restaurant-list | 맛집 | 페이지 이동 버튼 오른쪽 |
| mypage-spec | 내 취업 스펙 | 프로필 이미지 아래 우측 |

## 배포 순서

1. 088 SQL을 기존 운영 DB 마이그레이션 방식으로 적용하고 런타임 계정 테이블 권한을 확인합니다. 초기값은 비활성입니다.
2. 백엔드/프론트엔드를 배포합니다. /api/events/pli/ CloudFront 캐싱 비활성화, 쿠키 및 POST 전달, 기존 game-overview SSE 활성 여부를 확인합니다.
3. 개발/스테이징 DB에서 다른 계정 동시 클릭, 동일 계정 동시 클릭, 실시간 소멸, 새로고침, 모바일 배치, 팝업 차단, Redis 장애를 검증합니다. 운영 당첨 기록을 테스트로 소비하지 않습니다. API 테스트는 backend/tests/test_pli_event.py에 있습니다. UI와 실제 DB 동시성은 별도로 검증합니다.
4. 운영 승인 후 SQL로 이벤트를 시작합니다. 이미 열려 있는 페이지는 새로고침 또는 포커스 재진입 시 활성 상태를 조회합니다.

```sql
UPDATE public.pli_event_state SET enabled = TRUE WHERE singleton = TRUE;
```

종료: UPDATE public.pli_event_state SET enabled = FALSE WHERE singleton = TRUE;

당첨자 조회(운영 권한 보유자만):

```sql
SELECT spot_id, member_id, claimed_at FROM public.pli_event_claims ORDER BY claimed_at;
```

자동 초기화는 하지 않습니다. 초기화가 필요하면 당첨 기록 백업 및 운영자 승인 후 이벤트를 종료하고 수행합니다.
