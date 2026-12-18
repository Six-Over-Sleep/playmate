# 02. 시스템 아키텍처

## 1. 목표 구성 (후속 구현 설계)

```mermaid
flowchart LR
  A[사용자 A / React] --> CF[CloudFront / HTTPS]
  B[사용자 B / React] --> CF
  CF --> S3[S3 / 정적 프론트엔드]
  CF --> NG[Nginx / API 및 WSS]
  NG --> API[FastAPI / 인증 및 대결 상태]
  API --> PG[(PostgreSQL / 경기·문제·제출·전적)]
  API <--> RD[(Redis / 매칭 큐·이벤트·연결 상태)]
  API --> JOB[채점 작업 처리기]
  JOB --> J[격리된 Judge0 환경]
  J --> JOB
  JOB --> PG
  JOB --> RD
  A --> WA[격리 origin / Pyodide Worker]
  B --> WB[격리 origin / Pyodide Worker]
```

CloudFront 및 Nginx의 WebSocket 경로, 오리진 전달 정책과 인증 쿠키 구성은 #277에서 검증한다. AWS 기존 S3/OAC, EC2/Nginx 기반 구성과 통합하되 Judge0는 별도 격리 환경을 사용한다. 구성도는 목표이며 배포 완료를 의미하지 않는다.

## 2. 책임 분리

| 구성 | 책임 | 상태 |
|---|---|---|
| React 19 / Vite 8 | 화면, 입력, 타이머 표시, 상태 수신 | #269 UI |
| Monaco Editor | 편집·문법 강조 | #270 |
| Pyodide / Web Worker | 공개 테스트·커스텀 stdin 실행 | #270 |
| FastAPI | 인증, 매칭·제출·결과 정책, WS | #273~276 |
| PostgreSQL | 경기·문제·제출의 영속 상태 및 전적 | #271~275 |
| Redis | 난이도별 큐, 연결·이벤트 전파, 임시 상태 | #273~276 |
| Judge0 | 비공개 TC 포함 신뢰 가능한 채점 | #272 |
| AWS/Nginx | 전송 보안, 배포·관측·격리 | #277~278 |

클라이언트 실행 결과는 편의 기능일 뿐, 승패 판정은 서버에서 수행한다. Worker 자체는 보안 경계가 아니므로 사용자 코드 실행 전용 origin을 별도로 구성하고 인증 정보에 접근하지 못하도록 한다.

## 3. 매칭·제출 흐름

```mermaid
sequenceDiagram
  participant A as 사용자 A
  participant S as FastAPI
  participant R as Redis
  participant D as PostgreSQL
  participant J as Judge0
  participant B as 사용자 B
  A->>S: 매칭 신청
  S->>R: 난이도 큐 등록
  B->>S: 매칭 신청
  S->>R: 두 사용자 원자적 확보
  S->>D: 경기 및 참가자 생성
  S-->>A: 매칭 완료
  S-->>B: 매칭 완료
  A->>S: 준비 완료
  B->>S: 준비 완료
  S->>D: 시작 및 마감 시각 확정
  S-->>A: 카운트다운 및 시작
  S-->>B: 카운트다운 및 시작
  A->>S: 코드 제출 + request_id
  S->>D: 접수 순서 부여 / 기회 예약
  S->>J: 격리 채점 작업 요청
  J-->>S: 결과 수집
  S->>D: 상태 확정 및 승리 후보 판정
  S->>R: 커밋된 이벤트 전파
  S-->>A: 결과 / 전적
  S-->>B: 결과 / 전적
```

## 4. 일관성과 장애 복구

- PG가 경기 및 채점 상태의 최종 권위이다. Redis Pub/Sub은 유실될 수 있으므로 재접속 시 DB 기반 스냅샷으로 복구한다.
- 매칭 큐 확보와 DB 생성 사이의 장애는 예약 식별자, TTL, DB 고유 제약 및 보상 처리로 관리한다. 중복 경기 생성 방지 및 고아 예약 복구를 검증한다.
- 경기 행 잠금 또는 동등한 직렬화 방식으로 제출 순서·기회·최종 결과를 확정한다. 채점 호출 중 DB 트랜잭션을 유지하지 않는다.
- DB 커밋 후 채점 작업과 이벤트 발행이 유실되지 않도록 영속 작업 레코드/아웃박스 또는 동등한 재처리 메커니즘을 도입한다. 외부 채점 요청 및 결과 수집은 멱등 처리한다.
- 서버 시각을 기준으로 카운트다운과 마감 처리. 클라이언트는 서버와의 시간 차이를 보정하여 표시한다.
- 운영 임계값, 인스턴스 사양, Redis 배치 및 비용은 #277 부하·비용 검토 후 확정한다.
