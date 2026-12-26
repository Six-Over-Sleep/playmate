# 17. 코딩 배틀 XP 및 종합 레벨 연동

## 1. 개발 개요

- Issue: #301
- Branch: feature/301-coding-battle-xp
- 기존 LINUX QUEST 및 Code Shuffle XP 정책 재사용
- 신규 DB 테이블 및 AWS 리소스 없음

## 2. XP 지급 정책

| 난이도 | XP |
|---|---:|
| 하 | 10 |
| 중 | 20 |
| 상 | 30 |

- 회원별 코딩 배틀 일일 최대 150 XP
- Asia/Seoul 기준 매일 00:00 초기화
- ACCEPTED 종료 사유의 승리자만 지급
- 패배, 무승부, 기권, 연결 종료, 무효 경기 미지급
- 잔여 한도만큼 부분 지급
- 한도 도달 후에도 게임 이용 가능
- 동일 경기 중복 지급 금지

## 3. 데이터베이스

기존 테이블 재사용:

- xp_award_policies
- xp_limit_policies
- member_xp_history
- member_levels
- level_policies

마이그레이션:

- 083_coding_battle_xp_policy.sql
- 083_coding_battle_xp_policy_rollback.sql

원장 식별자:

- source_type: CODING_BATTLE
- source_id: match_id
- event_key: CODING_BATTLE:MATCH:{match_id}
- activity_date: 경기 종료 시각의 KST 날짜

## 4. 트랜잭션 및 동시성

1. 경기 행 FOR UPDATE 잠금
2. 경기 종료 및 참가자 상태 확정
3. XP 지급 자격 확인
4. SAVEPOINT 생성
5. 회원 레벨 행 FOR UPDATE 잠금
6. 중복 지급 및 일일 한도 확인
7. XP 원장 INSERT
8. 종합 XP 및 레벨 UPDATE
9. COMMIT

복구 가능한 XP 오류는 SAVEPOINT로 되돌린다.
예상하지 못한 오류는 전체 트랜잭션으로 전파한다.

## 5. API 및 UI

GET /api/coding-battle/matches/{match_id}/result

응답 필드: xp_awarded

XP 지급량은 기존 원장에서 조회하며 재계산하지 않는다.
마이페이지 XP 획득 내역에는 난이도별 한글 활동명을 표시한다.

## 6. 테스트 결과

- 백엔드 관련 회귀 테스트: 343 passed, 59 skipped
- XP 단위 테스트: 42 passed
- PostgreSQL 18.7 통합 테스트: 11 passed
- 프론트엔드 결과 매핑 테스트: 21 passed
- Vite 프로덕션 빌드: PASS

## 7. 통합 테스트 재현

PLAYMATE_CB083_TEMPLATE_URL 환경변수에
로컬 일회용 PostgreSQL 테스트 템플릿 DB 주소를 설정한다.

필요 SQL: 000, 023, 025, 027, 083

python -m pytest backend/tests/integration/test_postgres_coding_battle_xp.py -v

테스트는 복제 DB에서 수행하며 기존 DB를 변경하지 않는다.

## 8. 기술적 한계 및 운영 적용 조건

- 브라우저 Pyodide 실행 결과는 조작 가능성이 있다.
- 서버가 보고된 결과를 검증하는 구조이며 신뢰 가능한
  서버 측 코드 실행과 동일하지 않다.
- XP 상한과 중복 방지는 채점 결과 조작 자체를 막지 않는다.
- XP 미지급 사유는 별도 저장하지 않는다.
- 전체 경기 생성부터 채점까지의 E2E 검증은 별도 필요하다.
- 운영 적용 전 채점 신뢰성 및 XP 악용 위험을 검토한다.
- DB 정책 적용 후 백엔드와 프론트엔드를 배포한다.
- 공용 및 운영 DB 적용은 아직 수행하지 않았다.
