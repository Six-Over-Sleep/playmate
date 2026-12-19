# 09. Python 실행 환경 구축

## 1. 작업 개요

- 관련 이슈: #270
- 상위 이슈: #268
- 작업 브랜치: feature/270-battle-python-runtime
- 병합 대상: feature/coding-battle
- 작업 일자: 2026-12-19

## 2. 기술 스택

| 기술 | 버전 | 사용 목적 |
|---|---|---|
| React | 19.3.1 | 프론트엔드 UI |
| Vite | 8.4.4 | 빌드 및 개발 서버 |
| Monaco Editor | 0.58.0 | Python 코드 에디터 |
| Monaco React | 4.7.0 | React 에디터 연동 |
| Pyodide | 314.0.8 | 브라우저 Python 실행 |
| DOMPurify | 3.5.1 | HTML 정화 및 보안 패치 |
| Web Worker | Web API | 비동기 실행 및 강제 종료 |
| iframe | Web API | 실행 Origin 분리 |
| postMessage | Web API | 실행 요청 및 결과 전달 |
| Node.js | 22.22.0 | 로컬 실행 전용 서버 |

## 3. 시스템 아키텍처

PLAYMATE React
    -> Monaco Editor
    -> iframe / postMessage
    -> Python Runner
    -> Module Web Worker
    -> Pyodide / WebAssembly
    -> 실행 결과 반환

일반 코드 실행은 브라우저에서 수행한다.
공식 제출의 Python 실행은 브라우저에서 수행하며, 운영 경기의 출력 비교와 승패 판정은 FastAPI에서 처리한다.

## 4. 파일 구조

frontend/
├── python_runner/
│   ├── serve.mjs
│   ├── serve.test.mjs
│   ├── bridge.html
│   ├── bridge.js
│   ├── bridge.test.mjs
│   ├── python.worker.js
│   ├── runner.js
│   ├── runner.css
│   └── index.html
└── src/components/game/coding-battle/
    ├── index.jsx
    ├── battleArena.module.css
    ├── components/
    │   ├── BattleArena.jsx
    │   ├── PythonEditor.jsx
    │   ├── PythonRunConsole.jsx
    │   └── RuntimeReadiness.jsx
    └── runtime/
        └── monacoSetup.js

## 5. 주요 구현 기능

- Monaco Editor 및 Python 문법 강조
- Python 코드 작성 및 자동 들여쓰기
- Pyodide 기반 Python 실행
- 공개 테스트 케이스별 실행 및 결과 비교
- 사용자 정의 표준 입력 지원
- 표준 출력 및 오류 출력 처리
- 실행 시간 제한 및 강제 종료
- 실행 중 중복 요청 방지
- 테스트 케이스별 Worker 초기화
- 대기실 실행 환경 사전 검증
- 화면 이탈 및 게임 종료 시 실행 자원 정리

## 6. 실행 정책

| 항목 | 정책 |
|---|---|
| 최대 코드 길이 | 30,000자 |
| 최대 입력 길이 | 16,000자 |
| 표준 출력 제한 | 32KiB |
| 표준 오류 제한 | 32KiB |
| Python 초기화 제한 | 60초 |
| 테스트별 실행 제한 | 3초 |
| 공개 테스트 최대 개수 | 3개 |
| 일반 코드 실행 횟수 | 제한 없음 |
| 정답 제출 횟수 | 최대 3회, 후속 구현 |
| Worker 재사용 | 사용하지 않음 |

## 7. 보안 정책

- PLAYMATE와 Python Runner의 Origin 분리
- iframe sandbox 설정
- postMessage Origin 및 source 검증
- 요청 ID 및 메시지 채널 검증
- CSP 기반 외부 네트워크 접근 제한
- Python Worker의 하위 Worker 생성 제한
- 정적 파일 허용 목록 적용
- GET 및 HEAD 요청만 허용
- 허용되지 않은 Host 접근 차단
- 사용자 출력값을 HTML이 아닌 문자열로 표시
- 코드 및 입력 크기 제한
- 실행 종료 시 Worker 강제 종료

브라우저 실행 환경은 완전한 보안 샌드박스가 아니다.
클라이언트 실행 결과는 위조 가능하며 신뢰 가능한 실행 증명으로 간주하지 않는다.
운영 환경의 별도 도메인 격리와 보안 검증은 #277, #278에서 수행한다.

## 8. DOMPurify 보안 조치

Monaco Editor 내부에는 DOMPurify 3.4.17이 포함되어 있었다.

npm overrides만으로 내장 모듈을 교체할 수 없으므로
Vite resolve.alias를 사용하여 DOMPurify 3.5.1로 연결했다.

프로덕션 소스맵 검사 결과:

    Monaco vendored DOMPurify: 0
    Patched DOMPurify: 1
    SECURITY CHECK: PASS

npm audit 결과: 취약점 0건

향후 Monaco 또는 DOMPurify 버전을 변경할 경우
동일한 번들 보안 검사를 다시 수행해야 한다.

## 9. 성능 최적화

Monaco 전체 기능 등록을 제거하고 필요한 기능만 등록했다.
Pyodide 정적 리소스에 ETag 기반 조건부 캐싱을 적용했다.

| 항목 | 변경 전 | 변경 후 |
|---|---:|---:|
| 코딩 배틀 JS | 1254.54 KB | 721.75 KB |
| 코딩 배틀 CSS | 121.52 KB | 83.39 KB |
| 변환 모듈 | 1540 | 1392 |
| 조건부 요청 | 200 | 304 |
| 일반 빌드 시간 | 1.82초 | 1.61초 |

코딩 배틀 JS 크기 약 42.47% 감소.
코딩 배틀 CSS 크기 약 31.38% 감소.

Monaco 대용량 번들 경고는 남아 있다.
기존 게임 페이지의 지연 로딩 구조를 유지한다.

## 10. 로컬 실행 방법

프로젝트 루트 기준 각 명령어를 별도 터미널에서 실행한다.

### FastAPI

    uv run --directory backend uvicorn app.main:app --reload --port 8000

### React

    cd frontend
    npm ci
    npm run dev

### Python Runner

    cd frontend
    npm run runner:dev

| 서비스 | 주소 |
|---|---|
| FastAPI | http://localhost:8000 |
| React | http://localhost:5173 |
| Python Runner | http://127.0.0.1:4174 |

PLAYMATE는 localhost:5173으로 접속해야 한다.
127.0.0.1:5173은 별도 Origin이므로 현재 연결 정책에서 허용하지 않는다.

## 11. 테스트 실행 방법

Python Runner 서버가 실행 중인 상태에서 별도 터미널로 실행한다.

    cd frontend
    npm run test:runner

기존 프론트엔드 회귀 테스트:

    $testFiles = Get-ChildItem .\src -Recurse -File -Filter "*.test.js"
    node --test @($testFiles.FullName)

프로덕션 검증:

    npm audit
    npm run build
    git diff --check

## 12. 검증 결과

| 검증 항목 | 결과 |
|---|---|
| Bridge 모의 테스트 | 17/17 PASS |
| Runner HTTP 테스트 | 15/15 PASS |
| 프론트엔드 회귀 테스트 | 160/160 PASS |
| 전체 자동화 테스트 | 192/192 PASS |
| 실패 테스트 | 0 |
| npm audit | 취약점 0건 |
| DOMPurify 번들 검사 | PASS |
| 프로덕션 빌드 | PASS |
| Pyodide ETag | 304 PASS |
| 독립 Python 실행 | PASS |
| 공개 테스트 케이스 | 2/2 PASS |
| 대기실 실제 실행 검증 | PASS |

Monaco 기능 최적화 이후의 키보드 동작 및 사용자 정의 입력,
게임 종료 시 자원 정리에 대한 브라우저 최종 회귀 검증은
별도로 수행한다.

## 13. 후속 개발

- #271: DB 설계 및 문제 데이터 구축
- #272: Pyodide 공식 채점 환경 구축
- #273: Redis 및 WebSocket 자동 매칭
- #274: 실제 대결 및 제출 관리
- #275: 승패 판정 및 결과 저장
- #276: 재접속 및 장애 대응
- #277: AWS 배포 및 운영 환경 구성
- #278: 통합 보안 및 부하 테스트

현재 구현은 로컬 개발 환경 전용이다.
실제 사용자 매칭, DB 문제 출제, 정답 제출 및 운영 배포는 미구현이다.
