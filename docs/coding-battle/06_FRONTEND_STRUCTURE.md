# 06. 프론트엔드 구조

## 1. 현재 구현 파일

```text
frontend/src/components/game/coding-battle/
├── index.jsx
├── codingBattle.module.css
├── battleLobby.module.css
├── battleArena.module.css
├── battleResult.module.css
├── components/
│   ├── BattleMain.jsx
│   ├── MatchingRoom.jsx
│   ├── WaitingRoom.jsx
│   ├── BattleCountdown.jsx
│   ├── BattleArena.jsx
│   └── BattleResult.jsx
└── utils/
    └── battleRules.js
```

기존 성장/게임 경로 `/growth/game/coding-battle`에서 `GamePlayPage.jsx`의 lazy import를 사용한다. 공통 게임 라우팅 변경 없이 폴더 단위로 분리하고 CSS Modules로 다른 게임에 대한 스타일 영향을 제한한다.

| 컴포넌트 | 역할 |
|---|---|
| index | 현재 화면, 난이도, 매칭/준비 타이머, 종료 결과 및 임시 전적 관리 |
| BattleMain | 규칙 접기/펼치기, 난이도 및 대결 정보, 시작 |
| MatchingRoom | 매칭 진행 및 취소 |
| WaitingRoom | 참가자, 실행환경 표시, 준비/취소 |
| BattleCountdown | 3초 카운트다운 |
| BattleArena | 문제, 코드 입력, 남은 시간, 실행/제출 UI, 포기 모달 |
| BattleResult | 승패 강조, 전적, 결과 정보, 양쪽 코드, 해설 영역, 재대결 |
| battleRules | 난이도, 시간, TC 개수, 제출 횟수, 카운트다운 공통 상수 |

## 2. 현재 상태 전환

```mermaid
flowchart TD
  MAIN[메인] -->|대결 시작| MATCHING[매칭]
  MATCHING -->|2초| WAITING[대기실]
  MATCHING -->|취소| MAIN
  WAITING -->|나가기| MAIN
  WAITING -->|준비 후 1초| COUNTDOWN[카운트다운]
  COUNTDOWN -->|3초| PLAYING[대결]
  PLAYING -->|정답 제출 성공 또는 포기 또는 시간 종료| RESULT[결과]
  RESULT -->|재대결| MATCHING
  RESULT -->|홈| MAIN
```

개발 환경 `import.meta.env.DEV`에서만 시작 가능하며, 운영 환경은 시작 버튼 비활성. 하단 DEV 안내 문구는 사용자 요청으로 제거했다. 임시 상대 이름·예시 문제 및 전적 안내는 실제 연동을 의미하지 않는다. `onFinish`로 종료 사유 및 본인 작성 코드를 상위에 전달한다. 결과 중복 확정 방지 및 타이머 정리 필요. 전적은 컴포넌트 생존 기간에만 유지되며 페이지 새로고침 또는 unmount 시 초기화된다.

## 3. 디자인 기준

기존 PLAYMATE 블루 계열과 둥근 카드 유지. 대결 화면은 좌측 문제/우측 코드·실행 결과, 모바일은 세로 배치. 결과 상단은 트로피 등 아이콘 아래 큰 승리/패배/무승부 문구, 승리 블루/패배 레드/무승부 그레이. 개인 전적 카드와 비율 막대, 좌우 코드 비교, 모범 답안 영역 제공. 모달은 native `dialog`와 CSS를 사용하며 대결 포기 중에도 타이머가 계속 진행된다. 키보드 포커스, ESC, 좁은 화면, reduced motion 확인 필요.

## 4. 후속 프론트 연동

#270: textarea를 Monaco로 교체하고 실행 전용 origin의 Worker와 요청 ID 기반 메시지로 Pyodide 로딩/실행/중단/타임아웃을 연결한다. 공개 TC와 직접 입력을 지원한다. #273~276: API/WS 어댑터, 실제 서버 스냅샷, 채점·결과, 재접속 상태를 연결한다. `battleRules` 값과 서버 정책의 불일치 검증이 필요하며 최종 권위는 서버이다.

현재 화면에는 예시 문제 하나만 있고 난이도별 실제 문제·TC 수는 미연동이다. 일반 실행 및 제출은 개발 환경에서 지원한다. 승리 기록 및 상대 제출 데이터는 임의 생성하지 않는다. 실제 백엔드 연동 전까지 운영 공개를 막는다.
