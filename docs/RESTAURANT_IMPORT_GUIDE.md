# 맛집 원본 데이터 적재 가이드 (Issue #228)

## 원본 출처와 이용조건

| 출처 | 제공기관 | 데이터셋 | URL |
|---|---|---|---|
| `SEOUL_GENERAL` | 서울특별시 | 서울시 일반음식점 인허가 정보 (OA-16094) | https://data.seoul.go.kr/dataList/OA-16094/S/1/datasetView.do |
| `SEOUL_REST` | 서울특별시 | 서울시 휴게음식점 인허가 정보 (OA-16095) | https://data.seoul.go.kr/dataList/OA-16095/S/1/datasetView.do |

- 이용조건: 두 공식 데이터셋 페이지의 `데이터 정보 > 이용허락범위` 표기는 **"이용허락범위 제한 없음"**이다 (2026-12-10 12:24 KST
  확인, 위 URL). 두 페이지에는 공공누리 유형 표기가 없다. 이전 문서·코드의 "공공누리 제1유형(출처표시)"는 근거가 없어 정정했다.
  이용조건이 바뀔 수 있으므로 운영 적용 전에 같은 페이지를 다시 확인한다.
- 출처 표시: 이용조건과 별개로 서비스 화면·문서에 제공기관(서울특별시)과 데이터셋 이름을 출처로 표시하고, 가공했다는 사실을 함께
  적는다 (화면 표시는 Frontend 작업으로 남아 있다).
- 가공 사실: 원본 CSV를 그대로 게시하지 않는다. 필요한 열(관리번호·상호·주소·업태·인허가 상태·날짜·좌표)만 읽고, 좌표를 EPSG:5174에서
  WGS84로 변환하며, 교육장 기준 직선거리·예상 도보시간·카테고리를 계산하고, 운영자 검수로 공개 대상을 고른다. 전화번호·종사자·
  면적·보증금 등 다른 열은 읽지 않는다. 카카오 장소 정보·리뷰·이미지·가격·메뉴·영업시간은 원본에 없으며 복사하지 않는다.
- 원본 파일·검수 목록·승인 파일은 저장소 밖(`C:\dev\project\restaurant-source\...`)에 둔다.

## 서울시 인허가 CSV 정제 (7-2)

PowerShell에서 두 출처의 파일을 명시한다. 한 출처만 점검할 때는 해당 옵션만 전달한다.

```powershell
$publicData = 'C:\dev\project\restaurant-source\public-data'
uv run --locked --no-sync --with pyproj==3.8.0 python database/scripts/prepare_restaurants.py `
  --general (Join-Path $publicData '서울시 일반음식점 인허가 정보.csv') `
  --rest (Join-Path $publicData '서울시 휴게음식점 인허가 정보.csv')
```

명령은 DB 접속 없이 집계 JSON을 출력한다. pyproj 3.8.0은 uv 임시 실행 환경에만 설치한다.
CSV를 CP949로 스트리밍하며 SHA-256을 같은 읽기에서 계산한다. 파일당 최대 512 MiB, 데이터 행
100만 개, 논리 레코드 128 Ki문자로 제한한다. 중복 및 버전 판정을 위해 한 출처의 정제 필드와 키를
메모리에 보존한다. 필수 헤더가 없거나 중복되거나 CSV 인용 구조가 잘못된 파일은 중단한다.
폭이 틀린 행 또는 적재에 쓰는 필드의 디코딩 손상은 격리한다. 미사용 필드에만 손상된 행은
다른 검증을 통과할 때 허용하며 글자나 원본 개인정보 대신 건수를 집계한다. 관리번호를
식별할 수 없는 행과 식별 가능한 격리 키는 기존 행 갱신 전에 검토해야 한다.

최종수정일자는 같은 출처 키의 버전 비교에 사용한다. 데이터갱신일자는 원본 전달 시각으로 별도
보존한다. 정제 내용이 같은 동일 버전은 하나로 접고, 데이터갱신일자가 있는 경우 가장 최근 값을
남긴다. 버전 누락·파싱 실패 또는 같은 버전의 상충은 키를 보류한다. 행 날짜와 시각은 한국 현지
시각으로 해석하고 날짜는 `date`, 행 시각은 DB `TIMESTAMP`에 맞는 한국 현지 naive `datetime`으로
유지한다. 실제 파일 수집 시각은 후속 단계 호출자가 제공한다. 스냅샷 시각은 공급자가 확인해 준
경우에만 전달하며 파일 수정일·다운로드일·처리일을 대신 사용하지 않는다.

EPSG:5174의 X/Y를 경도·위도 순의 EPSG:4326으로 변환한다. 유한값과 서울 주변 참고 사각 범위를
검증한다. 기준점은 공공 상가정보 20260930의 대륭테크노타운 17차 건물 대표점으로, 출입구 좌표는
미확인이다. 1km 판정은 Haversine 실수 거리로 하고 표시 거리는 0.5m 이상 올린다. 예상 도보시간은
표시 거리에서 `max(1, ceil(distance_m / 67))`을 계산한 직선거리 기반 추정이다.

업태의 카테고리와 공개 적합성을 각각 집계한다. 초기 후보에는 정상 인허가·유효한 버전·1km 이내
좌표·명시적 허용 업태가 필요하다. 명시적 주점과 편의점·키즈카페는 제외하고, 미등록·기타·혼합
업태는 검수로 보낸다. 회식 카테고리는 자동 배정하지 않는다. 정확한 상호·전체 주소가 같은 복수
관리번호는 1km 정상 후보에서 따로 집계하고 자동 병합하지 않는다.

좌표 누락·오류 행, 범위 밖 행, 제외 업태와 폐업은 신규 후보에 포함되지 않더라도 기존 식별자
대조용으로 파서 결과에 남는다. 저장 필드 투영에 좌표가 없으면 NULL이며, 후속 UPSERT에서
기존 좌표를 덮어쓸 값으로 사용하면 안 된다. 신규·갱신의 상태와 공개 전이는 후속 단계가
결정한다. 가격·추천 메뉴·영업시간은 원본 관리 필드에 포함하지 않아 신규 행에서 기본 NULL을
사용하고 기존 값은 인허가 갱신에서 보존할 수 있다.

## 가상 데이터 반복 적재 (7-3)

실제 서울시 파일의 적재 경로는 아래 8단계 도구(`import_seoul_restaurants`)뿐이다. 이 절의 fixture 경로는 가상 데이터 전용이다.
가상 fixture 적용은 새 스키마를 적용한 일회용 PostgreSQL DB에서 통합 테스트를 실행해 검증한다.
프로젝트 실행 환경과 테스트 DB 설정이 준비된 PowerShell에서 실행한다.

```powershell
uv run --locked --no-sync --with pytest --with pyproj==3.8.0 python -m pytest -q -rs backend/tests/integration/test_postgres_restaurant_import_228.py
```

`PLAYMATE_LOCAL_TEST_DB_URL`은 로컬 컨테이너 `127.0.0.1:55432/playmate_test`의 접속 URL을 사용한다.
테스트는 이를 관리 접속으로 사용해 `restaurant_073_test_<8자리 hex>` DB를 만들고 그 DB에만
fixture를 적용한 후 정리한다. 실제 CSV 경로나 정제 JSON을 쓰기 입력으로 받지 않는다.
쓰기 함수는 가상 전용 관리번호 `PM-SEOUL-FIXTURE-` 뒤에 숫자 10자리가 있는 정제 키만 받는다.
이 패턴은 실제 파일의 관리번호와 쓰기 대상을 분리하는 제한이다. 데이터가 가상으로 생성됐음을
독립적으로 증명하는 장치는 아니다. 새 fixture 기본 공개 상태는 HIDDEN이며, 테스트에서만
`publish_fixture=True`로 신규 공개 상태를 명시적으로 시뮬레이션한다.

URL과 libpq 파서 양쪽에서 루프백 단일 호스트·포트·DB 이름을 확인한다. 호스트·포트 우회 URL과
PGSERVICE/PGSERVICEFILE을 거부하며, 명시적으로 hostaddr·port·dbname을 넘긴 후 실제 TCP 상대와
current_database도 확인한다. 루프백의 SSH 터널이 실제 원격 서버로 포워딩하는지는 이 검사로
증명할 수 없다. 지정한 테스트 컨테이너 포트 바인딩을 별도 확인한다.

### 쓰기 진입점 구분

- 공통 트랜잭션(최신성·격리·폐업 숨김·잠금·이력)은 `database/scripts/restaurant_import_core.py` 하나다. 가상·실제 경로가 같은 코드를
  쓰며, 업무 로직을 복제하지 않는다. 코어 함수는 진입점의 사전 검사를 거쳤다고 가정하므로 임의 커서로 직접 호출하지 않는다.
- 가상 fixture: `import_seoul_restaurant_fixtures.apply_fixture`. 가상 관리번호(`PM-SEOUL-FIXTURE-` + 숫자 10자리),
  `restaurant_073_test_<8자리 hex>` DB, `127.0.0.1:55432`, 공급자 스냅샷 시각을 접속 전에 확인한다. 승인 파일이 없고 우회 옵션도 없다.
- 실제 원본: `import_seoul_restaurants.apply_reviewed` (8단계 절 참고). 승인 파일·원본 해시·사용자가 승인한 승인 파일 해시를 접속 전에
  확인하고, 현재는 로컬 리허설 DB(`restaurant_080_rehearsal_test_<8자리 hex>`)에만 쓴다. 가상 관리번호는 받지 않는다.
- 구 카카오 `import_restaurants.py`는 구 스키마 기록용 읽기 전용 dry-run만 남겼다. `--apply`는 입력을 읽거나 DB에 접속하기
  전에 거부한다 (종료 코드 2). 이 파일의 DSN·접속 안전장치 함수는 두 쓰기 경로와 테스트가 그대로 쓴다.

### 파일 최신성 (공급자 스냅샷)

- 정제와 dry-run은 공급자 시각 미확인을 표현할 수 있다. **일반 파일 적용(SNAPSHOT)은 공급자 스냅샷 시각을 반드시 요구한다**
  (없으면 접속 전 거부). 예외는 빈 출처에만 허용하는 명시적 최초 적재(INITIAL, 8-1단계 절)뿐이다.
- `restaurant_import_runs.import_mode`(NOT NULL): `SNAPSHOT`은 `source_snapshot_at` 필수, `INITIAL`은 NULL이어야 한다
  (`ck_restaurant_import_runs_mode_snapshot`, `IS TRUE`로 UNKNOWN 통과 차단). 출처별 INITIAL은 최대 1건
  (`uq_restaurant_import_runs_initial`). 스냅샷 시각 없는 이력이 생긴 출처는 이후 파일 순서를 판단할 수 없으므로, 그 출처의
  후속 적재는 모두 거부한다 (INITIAL을 "가장 오래된 시각"으로 보지 않는다).
- 다운로드 시각·현재 시각·파일 수정 시각·파일 안의 최대 데이터갱신일자를 공급자 시각으로 대신 쓰지 않는다. 실제 파일의 기준
  시각은 승인 파일의 `supplier_snapshot`(공급자 근거 포함)으로만 받는다 (8단계 절). 일반 force 우회 옵션은 두지 않는다.
- 같은 출처에서 다른 해시의 파일은 기존 최대 스냅샷 시각보다 엄격히 최신이어야 한다 (과거·동일 시각의 다른 파일 거부).
  출처(일반·휴게)별 기준선은 독립이다.
- 같은 출처·같은 SHA-256: 기록된 스냅샷 시각과 같으면 재처리로 보고 음식점·이력을 바꾸지 않는다 (수집 시각만 다른 재다운로드
  포함, 첫 이력 보존). **기록과 다른 스냅샷 시각이면 거부**한다. 다른 출처의 같은 해시는 별도 이력이다.
- INITIAL 이력이나 이전 071(NULL 허용)에서 남은 NULL 이력이 있으면 자동 복구하지 않고 그 출처의 적용을 거부한다
  (기준선 확정 절차 필요).

### 행 최신성 (최종수정일자)

| 입력 행 (정상 파싱) | 기존 DB 행 | 처리 |
|---|---|---|
| 더 오래된 수정 시각 | 있음 | 건너뜀 (`stale_rows`) |
| 같은 수정 시각 + 같은 내용 지문 | 있음 | 변경 없음 |
| 같은 수정 시각 + 다른 내용 | 있음 | **파일 전체 거부** (공급자가 수정 시각 없이 정정하는지 미확인. 8단계에서 두 시점 원본 비교) |
| 더 최신 + 화면 정보 같음 | 있음 | 버전·지문·수집 시각만 전진, `updated_at` 유지 (T1→T3→T2 역행 방지) |
| 더 최신 + 정보 다름 | 있음 | 갱신, `updated_at` 갱신 |
| 수정 시각 없음 (또는 기존 행 버전 없음) | 있음 | 폐업(03/02)이면 공개만 HIDDEN, 아니면 변경 없음. 상태·버전·필드는 덮어쓰지 않고 검수 목록에 남긴다 |

### 격리(quarantine) 정책

파싱에 실패한 행(인코딩 손상·날짜 오류 등)도 관리번호를 읽을 수 있으면 최종수정일자·영업상태코드·상세영업상태코드를 각각
독립적으로 판독해 근거로 남긴다. 손상되거나 해석할 수 없는 필드는 다른 값으로 대체하지 않는다 (`unreadable`/`missing`).
폐업 근거는 두 상태 코드를 모두 판독했고 03/02일 때만 인정한다.

같은 파일의 같은 키에 정상 행과 격리 행이 섞이면: 정상 행의 수정 시각이 모든 격리 행보다 **엄격히 최신**일 때만 정상 행을 적용한다
(`superseded_quarantine_rows`). 같은 시각이거나 격리 행 시각을 알 수 없거나 격리 행이 더 최신이면 키 전체를 격리한다.
판단은 키별 집합으로 하므로 파일 안의 행 순서와 무관하다.

격리 키가 기존 DB 행과 만나면 격리 값은 어떤 필드에도 쓰지 않고, 공개 상태만 다음처럼 정한다.

| 격리 근거 (기존 DB 수정 시각 대비) | 처리 | 검수 사유 |
|---|---|---|
| 하나라도 더 최신 | 공개 행 HIDDEN | `newer_quarantine` |
| 같은 시각 + 판독 가능한 폐업 근거, 기존 행이 CLOSED 아님 | **파일 전체 거부** (정상 행 간 같은 시각 충돌과 같은 정책, 어느 쪽도 확정하지 않음) | - |
| 시각 미확인 + 판독 가능한 폐업 근거 | 공개 행 HIDDEN | `closure_without_version` |
| 시각 미확인 + 폐업 근거 없음 | 변경 없음 | `unknown_version_quarantine` |
| 같은 시각 (폐업 충돌 아님) | 변경 없음 | `same_version_quarantine` |
| 모두 더 오래됨 | 변경 없음 | `stale_quarantine` |

- 이미 숨겨진(수동 포함) 행은 그대로 둔다 (`already_hidden`). 공급자 스냅샷이 최신이라는 사실만으로 행의 최신성을 인정하지 않는다.
- 관리번호를 읽을 수 없는 행이 있으면 파일 전체 적용을 거부한다.
- DB에 없는 격리 키는 등록하지 않고 `quarantined_keys_not_stored`로만 센다.

### 검수 목록과 재공개

- 자동 숨김(폐업·정책·격리·날짜 없는 폐업)과 격리·버전 미확인 판단은 기존 음식점마다 `restaurant_import_runs.result_counts`의
  `review` 배열에 `restaurant_id`·`source_record_id`·`reason`·`action`(`hidden`/`already_hidden`/`unchanged`)으로 남는다.
  같은 내용이 적용 함수의 반환값에도 있다. 별도 관리자 화면은 없다.
- 숨김은 이후 정상 자료가 와도 자동으로 풀리지 않는다. 운영자가 검수 목록의 내부 ID로 확인한 뒤 승인 절차로 재공개한다.

### 상태 전이 및 보호할 필드

복합 키로 기존 음식점을 먼저 찾고, 신규는 1km 내 정상 인허가·유효한 좌표·허용 업태만 등록한다.
최신 자료에서 폐업·반경 이탈·제외/보류 업태·좌표 결손·불명확한 상태가 확인되면 기존 행을 숨긴다.
좌표와 주소가 빠진 폐업도 기존 키로 상태를 적용하고 마지막 유효 좌표와 주소를 보존한다.

카테고리는 MVP에 수동 분류 기능이 없으므로 **최신 유효 인허가 행의 업태로 자동 갱신**한다 (예: 한식 → 커피숍이면 KOREAN → CAFE,
실질 정보 변경이므로 `updated_at` 갱신). 회식(`GROUP_DINING`)은 자동 배정하지 않으며, 직접 SQL로 넣은 카테고리도 다음 최신 행에서
자동 값으로 바뀐다. 수동 분류를 도입할 때 자동값과 수동값의 우선순위(별도 컬럼 등)를 따로 설계한다. 숨김 정책은 카테고리와 무관하게
업태 판정으로 적용한다.

가격·메뉴·시간·내부 ID·생성 시각·후기·스크랩은 유지한다. 파일에서 누락된 키는 집계만 하고 폐업이나 삭제로 해석하지 않는다.
재인허가의 새 관리번호는 별도 후보로 처리한다.

071은 VISIBLE 행의 표시 거리(`distance_m`)를 1000 이하로 제한한다 (`ck_restaurants_visible_distance`). 실제 1km 판정은 반올림 전
거리로 하며(반올림 후 1000이어도 실제 1000m 초과면 공개하지 않음), 이 제약은 직접 SQL로 반경 밖 거리 값을 가진 행을 공개하는
것만 막는다. 허위 거리 입력이나 업태 정책까지 DB가 막지는 않는다.

입력은 DB 연결 전에 파싱·변환한다. 적재는 advisory transaction lock을 먼저 획득하고(다른 적재가 있으면 즉시 실패),
대상 행을 키 순서로 FOR UPDATE 잠금한 뒤 최대 500행씩 쓰며 한 번 커밋한다. 음식점 갱신·숨김과 성공 이력은 같은 트랜잭션이며
중간 오류나 이력 기록 실패 시 전부 롤백한다. 후기·스크랩의 FOR SHARE와 충돌할 때는 먼저 잠근 쪽이 끝나면 상태를 재확인한다.

### 실제 pyproj 검증

통합 테스트 대부분은 좌표 변환을 고정값으로 대신하지만, `test_real_pyproj_epsg5174_fixture_reaches_postgres`는 pyproj 3.8.0으로
EPSG:5174 가상 좌표를 변환해 PostgreSQL 적재까지 확인한다 (중심 0m, 북쪽 950m 공개 후보, 1,050m·축 뒤바뀜 제외).
`uv run --locked --no-sync --with pytest --with pyproj==3.8.0`로 실행한다. 프로젝트 런타임 의존성에는 pyproj를 넣지 않는다.

## 실제 원본 검수·승인·적용 (8)

실제 파일은 아래 순서로만 다룬다. 1~3은 DB에 접속하지 않는다. 명령은 저장소 루트에서 실행한다.

```powershell
$publicData = 'C:\dev\project\restaurant-source\public-data'
$review = 'C:\dev\project\restaurant-source\review\stage8-20261210'
```

1. **검수 목록 생성** (`review`): 두 CSV를 읽어 저장소 밖 폴더에 UTF-8 BOM CSV 3개와 요약을 만든다. 기존 파일은 덮어쓰지 않는다.

   ```powershell
   uv run --locked --no-sync --with pyproj==3.8.0 python -m database.scripts.import_seoul_restaurants review --general (Join-Path $publicData '서울시 일반음식점 인허가 정보.csv') `
     --rest (Join-Path $publicData '서울시 휴게음식점 인허가 정보.csv') --out $review
   ```

   | 파일 | 내용 |
   |---|---|
   | `restaurant_candidates.csv` | 자동 공개 후보 (1km·정상 인허가·허용 업태). `공개 승인 여부` 기본 `N`, `검수 사유` 빈칸 |
   | `restaurant_review_pending.csv` | 1km·정상 인허가지만 업태 미분류·최종수정일자 없음 (승인 불가) |
   | `restaurant_excluded.csv` | 1km·정상 인허가지만 제외 업태 (주점·편의점·키즈카페, 승인 불가) |
   | `review_summary.json` | 원본 SHA-256·바이트·집계, 목록별 건수, 카테고리·거리 분포, 중복 의심·확인 표시 건수 |

   - 열: 출처·관리번호·원본 SHA-256·상호·카테고리·원본 업태·도로명·지번주소·직선거리·예상 도보시간·인허가 상태·최종수정일자·
     데이터갱신일자·API와 같은 정책의 카카오맵 검색 링크·중복 의심 그룹·운영자 확인 표시·자동 판정. 전화번호 등은 넣지 않는다.
   - `자동 판정`의 후보 문구는 "실제 영업 여부는 미확인"이다. 인허가 정상은 영업 확인이 아니다.
   - 중복 의심 그룹: `D-xxx` 같은 건물(도로명 건물번호까지)·같거나 포함 관계인 상호, `N-xxx` 같은 상호·다른 건물. 표시만 하고 병합하지 않는다.
   - 운영자 확인 표시(상호 키워드 기반 힌트): 구내식당·위탁급식, 외부인 출입 제한 시설, 주 업종이 음식점이 아닐 수 있음(PC방·호텔·
     편의점 상호), 대형마트·매장 내 코너. 판정을 바꾸지 않는다.
   - 수식 주입 방지: `=`, `+`, `-`, `@`, 탭, CR로 시작하는 셀은 앞에 `'`를 붙인다 (상호가 그런 문자로 시작하면 `'`가 보인다).

2. **검수**: 후보 파일에서 공개할 행의 `공개 승인 여부`를 `Y`로 바꾸고 `검수 사유`를 적는다. `Y`만 승인이며 `N`·빈칸은 미승인,
   그 밖의 값은 오류다. Excel에서는 **CSV UTF-8** 형식으로 저장한다 (다른 인코딩은 거부).

3. **승인 파일 생성** (`build-manifest`): 원본을 다시 읽어 해시·행 수를 넣고, 승인 행이 현재 후보인지 확인한 뒤 새 파일로만 쓴다.
   공급자 스냅샷 시각이 없으면 이 형식(SNAPSHOT)은 만들 수 없다. 빈 출처의 최초 적재는 8-1단계 절의 `--initial-load`를 쓴다.

   ```powershell
   uv run --locked --no-sync --with pyproj==3.8.0 python -m database.scripts.import_seoul_restaurants build-manifest --source-kind SEOUL_GENERAL `
     --source (Join-Path $publicData '서울시 일반음식점 인허가 정보.csv') --reviewed <검수한 후보 CSV> --out <승인 파일.json> `
     --collected-at '<다운로드 시각>' --snapshot-at '<공급자 스냅샷 시각>' --snapshot-basis-type SUPPLIER_CONFIRMATION `
     --snapshot-basis-reference '<근거: 공급기관 회신 문서 등>' --approved-by '<검수자>' --approved-at '<승인 시각>'
   ```

   ```json
   {
     "manifest_version": 2,
     "mode": "SNAPSHOT",
     "source": {"source_kind": "SEOUL_GENERAL", "provider": "서울특별시", "dataset_id": "OA-16094",
                "dataset_name": "서울시 일반음식점 인허가 정보",
                "dataset_url": "https://data.seoul.go.kr/dataList/OA-16094/S/1/datasetView.do",
                "license": "이용허락범위 제한 없음", "file_sha256": "<64 hex>", "file_bytes": 224585313,
                "input_rows": 540296, "collected_at": "YYYY-MM-DD HH:MM:SS"},
     "supplier_snapshot": {"at": "YYYY-MM-DD HH:MM:SS", "basis_type": "SUPPLIER_CONFIRMATION",
                           "basis_reference": "<공급자에게서 나온 근거>"},
     "review": {"approved_by": "<검수자>", "approved_at": "YYYY-MM-DD HH:MM:SS"},
     "approved_ids": ["<관리번호>", "..."]
   }
   ```

4. **검증 dry-run** (`apply`, 기본값): 승인 파일과 원본을 대조만 하고 DB에 접속하지 않는다. 출력의 `manifest_sha256`을 사용자에게 보고한다.

   ```powershell
   uv run --locked --no-sync --with pyproj==3.8.0 python -m database.scripts.import_seoul_restaurants apply --source-kind SEOUL_GENERAL --source <원본 CSV> --manifest <승인 파일.json>
   ```

5. **적용** (`apply --execute --approve-manifest-sha256 <사용자가 승인한 해시>`): 기본 대상(`--target rehearsal`)은
   `PLAYMATE_LOCAL_TEST_DB_URL`이 `127.0.0.1:55432/restaurant_080_rehearsal_test_<8자리 hex>`일 때만 쓴다. 운영 대상은 INITIAL만
   받으며 절차는 아래 "운영 최초 적재 (9)"를 따른다.
   `--report <저장소 밖 경로>`를 주면 결과(성공·중단)를 JSON으로 남긴다 (새 파일만).

### 승인 파일 검증 (모두 DB 접속 전)

| 검사 | 거부 조건 |
|---|---|
| 구조 | 알 수 없는·빠진 키, 중복 JSON 키, NaN, 버전 불일치, 2 MiB 초과, 승인 ID 5,000개 초과·문자열 아님·중복 |
| 출처 | `source_kind`·제공기관·데이터셋 ID·이름·URL·이용조건이 공식 값과 다름, 다른 출처 파일에 사용 |
| 원본 일치 | 원본 SHA-256·바이트·원시 행 수 불일치 (해시는 파싱과 같은 읽기에서 계산해 해시와 파싱 내용이 같다) |
| 승인 ID | 원본에 없음, 격리 키, 반경 밖, 정상 인허가 아님, 좌표 없음, 최종수정일자 없음, 제외·미분류 업태 |
| 모드 | `mode`가 `SNAPSHOT`·`INITIAL`이 아님. INITIAL인데 `--initial-load`가 없음, `--initial-load`인데 INITIAL이 아님 |
| 공급자 기준 시각 (SNAPSHOT) | 시각 없음, 근거 유형이 공급자 근거(`SUPPLIER_PUBLISHED`, `SUPPLIER_CONFIRMATION`)가 아님, 근거 설명 10자 미만 |
| 공급자 기준 시각 (INITIAL) | 시각이 null이 아님, 근거 유형이 `NONE_INITIAL_LOAD`가 아님, 근거 설명 10자 미만 |
| 시각 순서 | `수집 ≤ 승인`이 아님, 승인 시각이 미래, 원본에 수집 시각 이후 수정·갱신된 행이 있음. SNAPSHOT은 `스냅샷 ≤ 수집`과 원본에 스냅샷 이후 수정·갱신된 행이 없음도 확인 |
| 승인 확정 | `--approve-manifest-sha256`이 승인 파일 해시와 다름 (승인 뒤 파일이 바뀐 경우) |

- 다운로드·파일 수정·처리 시각이나 파일 내 최대 데이터갱신일자를 스냅샷 시각으로 쓰지 않는다. 도구가 시각을 만들지 않는다.
  "원본 행 시각 ≤ 수집 시각" 검사는 일관성 검사일 뿐 저장하거나 기준 시각으로 쓰지 않는다.
- 버전 1 승인 파일(이전 이용조건 문구, `mode` 없음)은 받지 않는다. 실제 승인 파일은 아직 만든 적이 없으므로 호환 기능을 두지 않았다.
- `approved_by`는 운영자가 적은 문자열이다. 권한을 인증하지 않는다. 승인 근거는 승인 파일 해시를 사용자가 확인하는 절차에 있다.
- 같은 원본을 다른 승인 파일로 다시 적용하면 거부한다 (이력의 `result_counts.approval.manifest_sha256` 비교). 같은 원본·같은
  승인 파일이면 재처리로 보고 아무것도 바꾸지 않는다.

### 최초·후속 적재 정책

- 신규 등록은 **승인된 자동 공개 후보만**, `VISIBLE`로 한다. 미승인 후보(`unapproved_new`)·검수 대기·제외·반경 밖은 등록하지 않는다.
- 이미 등록된 음식점은 승인 여부와 무관하게 기존 정책(행 최신성·격리·폐업/반경 이탈/업태 숨김·필드 보존)을 그대로 따른다.
  승인 목록에 기존 음식점이 있어도 재공개하지 않는다 (`approved_already_stored`, 자동 재공개 금지).
- 이력 `result_counts.approval`에 승인 파일 해시·버전·데이터셋 ID·승인 건수·승인 ID 목록 해시·검수자·승인 시각·스냅샷 근거를 남긴다.
- 같은 시각 내용 충돌·같은 시각 폐업 근거 충돌은 키를 모두 모은 뒤 파일 전체를 중단한다. 출력·`--report`에 `restaurant_id`·
  `source_record_id`·사유만 남긴다 (행 내용·접속 정보 없음). 중단된 적재는 이력에 남지 않으므로 이 보고서로 확인한다.

### 운영 적용

9단계에서 INITIAL 최초 적재만 열었다. 아래 "운영 최초 적재 (9)"를 따른다. 운영 SNAPSHOT 갱신·기준선 전환·강제 실행은 없다.

## 공급자 기준 시각 없는 최초 적재 (8-1)

공급자 기준 시각 조사(2026-12-10) 결과, 공식 페이지·다운로드 응답(Last-Modified·ETag·날짜 파일명 없음)·Open API 어디에도 파일별
기준 시각이 없었다. 페이지의 "데이터 갱신일"(날짜 단위)은 같은 파일 안의 최대 데이터갱신일자보다 이른 경우가 있어 상한으로도 쓸 수
없다. 그래서 **음식점·이력이 없는 출처에 한해** 기준 시각 없이 승인 후보만 등록하는 최초 적재를 둔다.

- 승인 파일: `"mode": "INITIAL"`, `"supplier_snapshot": {"at": null, "basis_type": "NONE_INITIAL_LOAD", "basis_reference": ...}`.
  `build-manifest --initial-load`로 만든다 (스냅샷 인자를 함께 주면 거부). 근거 설명에는 기준 시각 미확인 사실이 들어간다.
- 실행: `apply --initial-load` (검증 dry-run), `apply --execute --initial-load --approve-manifest-sha256 <해시>` (리허설 DB).
  운영 DB는 "운영 최초 적재 (9)"의 `--target production` 절차로만 한다.
  INITIAL 승인 파일은 `--initial-load` 없이, `--initial-load`는 INITIAL 승인 파일 없이 쓰이지 않는다 (둘 다 접속 전 거부).
- 검증은 SNAPSHOT과 같다 (원본 해시·크기·행 수, 승인 파일 해시, 승인 후보 조건, 최종수정일자 필수, 수집·승인 시각). 스냅샷 시각과
  행 시각의 비교만 할 수 없어서 빠진다.
- 트랜잭션: 기존 advisory lock(`pg_try_advisory_xact_lock(740228001)`, 맛집 적재 전체 공통·대기 없음)을 잡은 뒤, 같은
  트랜잭션 안에서 그 출처의 이력 0건과 음식점 0건을 확인한다 (잠금 밖 사전 조회는 쓰지 않는다). 승인 후보만 `ON CONFLICT` 없는
  INSERT로 넣고(`VISIBLE`, `source_snapshot_at` NULL), 같은 트랜잭션에서 `import_mode = 'INITIAL'` 이력을 남긴다. 기존 음식점을
  UPDATE·DELETE하지 않는다. 중간 실패는 전부 롤백한다.
- 동시 요청: 잠금 중이면 즉시 거부한다. 잠금을 거치지 않은 요청도 음식점 키 UNIQUE 또는 출처별 INITIAL 1건 인덱스에서 실패한다.
- 출처별 독립: 일반음식점의 INITIAL은 휴게음식점 판단에 영향을 주지 않는다.
- 같은 원본·같은 승인 파일 재실행: `{"duplicate_file": 1, "import_mode": "INITIAL"}`을 돌려주고 아무것도 쓰지 않는다. 같은 원본을
  다른 승인 파일로, 또는 다른 원본으로 다시 최초 적재하면 거부한다.
- **후속 갱신 금지**: INITIAL 이력이 있는 출처에는 공급자 기준 시각이 있는 원본(SNAPSHOT)도 적용하지 않는다. 최초 원본과 새 원본의
  관계를 확정하는 기준선 절차는 아직 없다 (구현하지 않음, `derived_watermark`·최대 데이터갱신일자 기반 순서 없음).

### 현재 차단 사항

- 공급자 스냅샷 시각과 그 근거가 없다. 실제 파일은 SNAPSHOT으로 적용할 수 없고, 빈 출처의 INITIAL만 가능하다.
- INITIAL 뒤 후속 갱신(기준선 확정) 절차가 없다. 최초 적재 뒤 폐업·변경은 반영되지 않는다.
- 공개 승인 373건(일반 292, 휴게 81)은 8-2단계에서 확정했고 로컬 리허설 DB에서만 적재했다 (운영 미적재).
- 운영 071 미적용. 운영 적재 역할 미생성. 운영 적재는 아래 9단계 절차와 사용자 별도 승인이 필요하다.
  071은 `import_mode`가 추가된 최종본이어야 하며, 이전 071을 적용한 DB는 기동 검사와 운영 사전 검사에서 거부된다.

## 운영 최초 적재 (9)

운영 DB에는 **INITIAL 최초 적재만** 한다. 새 적재 업무 로직은 없다. `apply --target production`은 리허설과 같은
`verified_input`(원본·승인 파일 검증)과 `write_reviewed` → `restaurant_import_core.apply_initial_transaction`을 쓰고,
그 앞에 `restaurant_import_production`의 접속 대상·역할·권한·071 검사만 더한다. 리허설·fixture 경로와 안전장치는 바뀌지 않았다.

### 명령

| 단계 | 명령 (저장소 루트, `uv run --locked --no-sync --with pyproj==3.8.0 python -m database.scripts.import_seoul_restaurants` 생략) | DB |
|---|---|---|
| dry-run | `apply --target production --initial-load --source-kind <출처> --source <원본> --manifest <승인 파일>` | 접속 안 함 |
| 사전 점검 | 위 + `--preflight --confirm-database playmate [--report <경로>]` | 읽기 전용 접속 |
| 적재 | 위 + `--execute --confirm-database playmate --approve-manifest-sha256 <해시> --report <저장소 밖 새 파일>` | INITIAL 쓰기 |

- 운영 대상에는 `--initial-load`와 INITIAL 승인 파일이 필수다. SNAPSHOT 승인 파일은 dry-run부터 거부한다.
- `--execute`에는 `--confirm-database playmate`, `--approve-manifest-sha256`, `--report`가 모두 필요하다. `--execute`와
  `--preflight`는 함께 쓸 수 없다. `--preflight`·`--confirm-database`는 리허설 대상에서 거부한다.
- 사전 점검은 출처 상태가 비어 있을 때만 `preflight_ok`(exit 0)이다. 이미 INITIAL 이력이 있거나 음식점·이력이 있으면
  `preflight_not_ready`(exit 1)이다.
- 결과 상태와 종료 코드는 아래 "결과 상태와 보고서"를 따른다.
- 접속 대상·역할을 바꾸는 옵션(`--host`·`--port`·`--dsn`·`--user`·`--force` 등)은 없다.

### 결과 상태와 보고서

상태는 **DB가 실제로 한 일**로 정한다. 보고서 저장 결과는 그와 따로 보고하며, DB 결과를 바꾸지 않는다.

| 상태 | exit | DB | 의미 |
|---|---|---|---|
| `applied` | 0 | 커밋됨 | 정상 적재 |
| `duplicate_file` | 0 | 변경 없음 | 같은 원본·같은 승인 파일이 이미 INITIAL로 기록됨 (멱등 재실행) |
| `preflight_ok` / `preflight_not_ready` | 0 / 1 | 읽기만 | 사전 점검 (`--preflight`) |
| `aborted` | 1 | 커밋 안 됨 | 정책 중단, COMMIT 전 DB 오류(`phase: write`), 서버가 거부한 COMMIT(`phase: commit`, SQLSTATE 있음) |
| `refused` | 2 | 쓰기 없음 | 입력·옵션·보고서 경로·접속 대상·역할·권한·071 검사 거부 (쓰기 트랜잭션 시작 전) |
| `committed_report_failed` | 3 | **커밋됨** | 적재(또는 `duplicate_file`)는 끝났고 보고서 쓰기·fsync만 실패 |
| `commit_unknown` | 4 | **알 수 없음** | COMMIT을 보냈지만 응답을 받지 못함 (연결 끊김 등, SQLSTATE 없음) |

- `aborted`의 근거: PostgreSQL은 COMMIT을 받기 전에는 아무것도 커밋하지 않는다. 그래서 COMMIT 전 오류는 롤백 호출 성공 여부
  (`rollback_confirmed`)와 무관하게 커밋되지 않은 것이 확정이다. 서버가 오류로 답한 COMMIT도 롤백이다.
- DB 오류는 오류 종류·SQLSTATE·서버의 주 메시지만 남긴다. 드라이버 원문(주소·계정이 들어갈 수 있음)은 출력하지 않는다.
- 결과 JSON은 표준 출력에 먼저 쓰고, 그 다음 보고서 파일에 쓴다. 표준 출력이 닫혀 있어도 결과는 바뀌지 않는다.
  보고서 쓰기가 실패하면 표준 오류에 `committed_report_failed`(커밋됨) 또는 `report_failed`(커밋 없음)와 전체 결과 JSON을 남긴다.
  보고서 실패만으로는 exit가 0이 되지 않는다 (커밋됐으면 3, 그 밖에는 원래 코드, 원래 코드가 0이면 2).

**보고서 파일 정책** (`--target production`에서 `--report`를 준 경우, `--execute`는 필수)

1. DB에 접속하기 전에 배타적 생성(`O_EXCL`, 권한 0600)으로 예약한다. 이미 있으면(덮어쓰지 않음), 상위 폴더가 없거나 폴더가
   아니면, 만들거나 쓸 수 없으면 `refused`(exit 2)이며 접속하지 않는다. 저장소 안 경로는 계속 거부한다.
2. 예약 직후 내용은 `{"status": "in_progress", "db_outcome": "unknown", ...}`이다. 적재 결과가 아니다.
3. 끝나면 같은 파일을 한 번 최종 결과로 바꾸고 fsync한다. 예약 뒤 거부되면 `refused` 결과가 들어간다.
4. 파일은 자동으로 지우지 않는다. 보고서가 `in_progress`이거나 비어 있거나 JSON이 아니면 그 실행은 끝까지 기록되지 못한 것이다.
   **보고서로 DB 상태를 추정하지 말고** 아래 복구 확인을 한다. 다음 실행에는 새 보고서 경로를 쓴다.

### 접속 대상 검증과 한계

- 고정 정책(코드): `127.0.0.1:5432`, DB `playmate`, 역할 `playmate_restaurant_loader`, `sslmode=require`, `gssencmode=disable`.
  주소·포트·DB·역할은 비밀값이 아니므로 코드에 고정했다. 사용자 입력 DSN, `DB_*`·`PLAYMATE_LOCAL_TEST_DB_URL`은 읽지 않는다.
  `hostaddr`를 직접 주어 이름 해석의 영향을 없앤다.
- 비밀번호만 `PLAYMATE_RESTAURANT_LOADER_PASSWORD` 또는 대화형 입력(화면 표시 없음)으로 받는다. 출력·보고서에 넣지 않는다.
- `PG`로 시작하는 환경변수가 하나라도 있으면 입력 파일을 읽기 전에 거부한다 (`PGHOST`·`PGHOSTADDR`·`PGSERVICE`·`PGOPTIONS`·
  `PGSSLMODE` 등이 대상·인증·세션을 바꿀 수 있다). 이름만 출력하고 값은 출력하지 않는다.
- 접속 뒤 확인: 실제 TCP 상대(`getpeername`)가 `127.0.0.1:5432`, `current_database()` = `playmate`,
  `current_user`·`session_user` = 적재 역할, `inet_server_port()` = 5432, PostgreSQL 주 버전 18, `pg_stat_ssl`과 드라이버 기준 SSL 사용.
  하나라도 다르면 연결을 닫고 거부한다. 접속 실패는 "SSL 연결 불가·인증 실패·DB 또는 역할 없음·서버 응답 없음"으로만 분류해
  보여 주고 드라이버 원문(주소·계정)을 출력하지 않는다.
- **한계**: 루프백 주소·포트·DB 이름·역할 이름은 "실행한 서버의 그 DB"를 가리킬 뿐, 그 서버가 운영 EC2라는 것을 인증하지 않는다.
  `sslmode=require`는 암호화만 하고 서버 인증서를 검증하지 않는다(루프백 전제). 그래서 **실행은 운영 EC2에 대한 승인된 SSM
  세션 안에서만** 한다는 절차가 운영 위치를 보장한다. 이를 우회하는 편의 옵션은 두지 않는다.

### 적재 전용 역할과 최소 권한

앱 역할(`playmate_app`)과 분리한 `playmate_restaurant_loader`를 쓴다. 역할은 이번 단계에서 만들지 않았다. DBA가 071 적용 뒤
관리자 역할로 만든다. 비밀번호는 문서·코드·명령 기록에 남기지 않는다.

```sql
-- psql 관리자 세션에서 (비밀번호는 \password로 입력, 명령 기록에 남지 않게)
CREATE ROLE playmate_restaurant_loader LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS
    NOINHERIT CONNECTION LIMIT 2 VALID UNTIL '<적재 예정일 다음 날>';
\password playmate_restaurant_loader
GRANT CONNECT ON DATABASE playmate TO playmate_restaurant_loader;
GRANT USAGE ON SCHEMA public TO playmate_restaurant_loader;
GRANT SELECT ON public.restaurants, public.restaurant_import_runs, public.restaurant_categories TO playmate_restaurant_loader;
GRANT INSERT (source_kind, source_record_id, category_code, name, road_address, lot_address, latitude, longitude, distance_m, walk_minutes, business_status, verification_result, closed_date, source_status_code, source_detail_status_code, visibility, source_modified_at, source_updated_at, source_snapshot_at, source_collected_at, source_content_sha256) ON public.restaurants TO playmate_restaurant_loader;
GRANT INSERT (source_kind, source_sha256, import_mode, source_snapshot_at, source_collected_at, input_rows, result_counts) ON public.restaurant_import_runs TO playmate_restaurant_loader;
```

| 권한 | 근거 (코드) |
|---|---|
| DB CONNECT, `public` USAGE | 접속, 표 접근 |
| `restaurants`·`restaurant_import_runs`·`restaurant_categories` SELECT | 잠금 뒤 빈 출처 확인(`check_initial`), 카테고리 8종(`_check_schema`) |
| `restaurants` INSERT (적재 21개 컬럼만) | `write_initial_inserts` (`COLUMNS`). ID·가격·메뉴·영업시간·생성/수정 시각은 기본값 |
| `restaurant_import_runs` INSERT (7개 컬럼만) | `write_history`. `applied_at`은 기본값 |
| advisory lock | `pg_try_advisory_xact_lock`은 PUBLIC 실행 함수라 추가 권한 없음 |
| identity 시퀀스 | 추가 권한 없음 (IDENTITY 기본값은 표 INSERT 권한으로 동작, 로컬 비슈퍼유저 역할로 확인) |

주지 않는 권한: DELETE, UPDATE(표·컬럼), TRUNCATE, REFERENCES, TRIGGER, MAINTAIN, DDL·스키마/DB CREATE, 다른 표 쓰기,
적재에 쓰지 않는 컬럼 INSERT, 시퀀스 UPDATE, SUPERUSER·CREATEROLE·CREATEDB·REPLICATION·BYPASSRLS, 다른 역할 소속.
사전 검사(`--preflight`와 `--execute` 직전, 읽기 전용 트랜잭션)는 이 목록을 실제 연결에서 확인하고, 필요한 권한이 없거나 그 밖의
권한이 하나라도 있으면 쓰기 전에 거부한다 (`has_*_privilege`라 소유·상속·`pg_write_all_data`도 포함).
`PUBLIC`의 DB CONNECT를 회수하는 변경은 앱 역할에 영향을 줄 수 있어 이 절차에 넣지 않았다. 함수 실행 권한은 검사하지 않는다.

**자격증명 전달·폐기**: 비밀번호는 DBA가 생성해 SSM 세션 안에서 `read -rs PLAYMATE_RESTAURANT_LOADER_PASSWORD; export ...`로만
입력하거나 대화형 입력을 쓴다 (채팅·이슈·PR·Parameter Store 평문 금지). 적재가 끝나면 `unset`하고,
`ALTER ROLE playmate_restaurant_loader NOLOGIN;` 뒤 다음 적재 계획이 없으면 `REVOKE`·`DROP ROLE`한다. `VALID UNTIL`로 만료를 걸어 둔다.

### 운영 스키마 사전 검사

`information_schema`는 권한으로 걸러지므로 `pg_catalog`로 본다. 판정은 `schema_check`의 071 함수를 재사용한다.
맛집 5개 표 존재, `restaurants` 적재 컬럼과 `restaurant_import_runs` 이력 컬럼, 출처 복합 UNIQUE, 파일 PK·스냅샷 UNIQUE·`import_mode`
CHECK·INITIAL 부분 UNIQUE 인덱스(이전 071 거부), 공개 거리 CHECK, `category_code` 외래키, 음식 종류 8종. 트랜잭션 안의 기존
`_check_schema`도 그대로 실행된다. 운영에서 `PLAYMATE_SCHEMA_CHECK=off`를 쓰지 않는다 (앱 기동 strict 검사와 별개).

### 부분 성공·장애 복구

- 두 출처는 각각 별도 명령·트랜잭션이다. 일반음식점만 성공하고 휴게음식점이 실패하면 **부분 성공**으로 보고한다.
- `committed_report_failed`, `commit_unknown`, 부분 성공에서 **자동 삭제·자동 재적재는 없다.** 성공 여부가 불명확하다는 이유로
  음식점·적재 이력을 지우지 않는다. 다른 승인 파일을 새로 만들어 재실행하지 않는다.
- 복구는 항상 읽기 전용 확인부터 한다. 같은 원본·같은 승인 파일로 `--preflight --confirm-database playmate`를 실행하면 출력의
  `checks.source_state`와 `readiness`가 다음을 보여 준다.

  | 확인 값 | 출력 위치 |
  |---|---|
  | 출처 | `source_kind` |
  | INITIAL 이력 유무·적용 시각 | `checks.source_state.runs`, `recorded[].import_mode`·`applied_at` |
  | 실제 등록 건수 | `checks.source_state.restaurants`, `recorded[].inserted` |
  | 원본 SHA-256 | `recorded[].source_sha256` ↔ `source_sha256` |
  | 승인 파일 SHA-256 | `recorded[].manifest_sha256` ↔ `manifest_sha256` |
  | 승인 ID 집합 | `recorded[].approved_ids_sha256`·`stored_ids_sha256`(저장된 관리번호 전체) ↔ `approved_ids_sha256` |

- 판정 (`readiness`):
  - `ready_for_initial_load`: 그 출처에 아무것도 없다 (커밋되지 않았음). 사용자 확인 뒤 같은 명령(새 보고서 경로)으로 `--execute`.
  - `initial_already_recorded_matches_this_manifest`: 이 원본·승인 파일로 이미 커밋됐고 저장된 관리번호 집합도 승인 목록과 같다.
    더 할 일이 없다. 다시 실행해도 `duplicate_file`이며 아무것도 쓰지 않는다.
  - `blocked`: 다른 원본·승인 파일의 이력이나 음식점이 있다. 실행하지 않고 원인을 조사한다 (삭제로 해결하지 않는다).
- 실패한 출처만 위 확인 뒤 다시 실행한다. 성공한 출처는 다시 실행할 필요가 없다 (해도 `duplicate_file`).
- 같은 확인을 관리자 읽기 전용 세션에서 SQL로 할 수도 있다:

  ```sql
  SELECT source_kind, import_mode, source_sha256, result_counts #>> '{approval,manifest_sha256}' AS manifest_sha256,
         result_counts #>> '{approval,approved_ids_sha256}' AS approved_ids_sha256, result_counts ->> 'inserted' AS inserted,
         applied_at
  FROM public.restaurant_import_runs ORDER BY source_kind, applied_at;
  SELECT source_kind, count(*) FROM public.restaurants GROUP BY 1 ORDER BY 1;
  ```

### 원본·승인 파일 전달 (제안, AWS 권한·버킷 미확인)

| 파일 | 바이트 | SHA-256 |
|---|---|---|
| 일반음식점 원본 `public-data\서울시 일반음식점 인허가 정보.csv` | 224,585,313 | `229fe933c3369f50e483dd998d25fe493fd1c18df79a998faa5db55f9abcc731` |
| 휴게음식점 원본 `public-data-20261210\서울시 휴게음식점 인허가 정보 (OA-16095, 2026-12-10 12시02분 KST 다운로드).csv` | 64,500,301 | `a5a5b0d9d8b5ac79119595120d22aa56620dcab0558e7fafed4860a0b1fd4805` |
| 일반음식점 승인 파일 `manifest_SEOUL_GENERAL_initial.json` (292건) | 9,725 | `1338814d5a2c5579f53715a29d906c61793c4a0e5eabeb4d6989d35f8fbd664f` |
| 휴게음식점 승인 파일 `manifest_SEOUL_REST_initial.json` (81건) | 3,391 | `5be09196665810b587feac8fe5661a3f7b6f629886a3a4ff456fcf494141db87` |

- 주의: `public-data`의 휴게음식점 CSV(2026-12-09 파일)는 해시가 달라 승인 파일과 맞지 않는다 (dry-run이 거부함). 위 표의 파일만 보낸다.
- 원본·승인 파일은 Git에 넣지 않는다. 공개 URL·무인증 공유를 쓰지 않는다.
- 권장: 기존 계정의 **비공개 S3 버킷 임시 접두어**(퍼블릭 액세스 차단, SSE 암호화)에 운영자가 올리고, EC2 인스턴스 역할에 그 접두어의
  `s3:GetObject`만 임시로 허용해 SSM 세션에서 `aws s3 cp`로 받는다. 버킷·IAM 권한이 없으면 만들기 전에 팀장 승인을 받는다
  (이번에 만들지 않았다). 대안: SSM Session Manager 포트 포워딩 + `scp`는 SSH 설정이 필요해 기존 구조와 다르므로 우선하지 않는다.
- EC2 보관 위치: `/var/tmp/playmate-restaurant-import/` (소유자 전용 `0700`, 파일 `0600`). 받은 뒤 `sha256sum`으로 위 표와 대조하고,
  다르면 진행하지 않는다. 적재·결과 확인 뒤 EC2 사본과 S3 임시 객체를 지우고 임시 IAM 권한을 회수한다.

### 실행 환경과 자원

- 적재 의존성: 프로젝트 잠금 의존성(psycopg2 등) + 임시 `pyproj==3.8.0` (`uv run --with`, 프로젝트 venv·`uv.lock` 변경 없음).
  EC2에 `uv`가 있는지, PyPI 접근(또는 미리 받은 휠)이 가능한지 사전에 확인한다. 확인 명령:
  `uv run --locked --no-sync --with pyproj==3.8.0 python -c "import pyproj; print(pyproj.__version__, pyproj.proj_version_str)"`.
- 로컬 측정 (Windows 11, Python 3.13, DB 무접속 운영 dry-run, 2026-12-10): 일반음식점 **22.8초·최대 작업 메모리 681 MiB**,
  휴게음식점 **5.9초·223 MiB**. 출처는 한 번에 하나만 실행하므로 동시 사용량은 출처별 최대값이다. Linux 값은 다를 수 있다.
  `--execute`는 같은 파싱 뒤 373건 이하 INSERT만 더한다.
- 운영 측정: EC2에서 dry-run을 `/usr/bin/time -v`로 감싸 `Maximum resident set size`·`Elapsed`를 기록한다.
- 사전 조건 (하나라도 미달이면 진행하지 않음): `free -m`의 available ≥ **1.5 GiB** (측정 최대값의 2배 이상), 원본 보관 위치와
  uv 캐시가 있는 파일 시스템의 여유 ≥ **1 GiB** (`df -h`), 뉴스·채용 수집 등 다른 배치가 실행 중이 아님, 부하가 낮은 시간대.

### 배포·실행 순서 (팀장 검수 후 확정)

`deploy-backend.yml`은 **main push(`backend/**` 변경) 때 자동으로 Backend를 배포**한다. 그래서 main 병합이 곧 배포이고, 운영
기동 검사(strict)가 071을 요구하므로 **071 적용과 앱 역할 검사가 끝나기 전에는 이 변경을 main에 병합하지 않는다.**
적재는 배포된 `/opt/playmate` 코드로 한다 (따로 푼 코드 사본으로 실행하지 않는다).

1. 최종 리뷰와 결함 수정.
2. 운영 환경 읽기 전용 사전 확인 (SSM): 기존 테이블 소유자, PUBLIC 권한(`SELECT nspacl FROM pg_namespace WHERE nspname = 'public'`,
   PUBLIC 쓰기 권한이 있는 표), 메모리·디스크, `uv`·PyPI 접근, `playmate-db-backup.timer` 최근 성공.
3. PR과 팀장 검수. 적재 시간대·담당자·롤백 담당 합의.
4. 운영 DB 백업(`pg_dump -Fc`)과 복구 절차 확인.
5. 최종 071 적용: **기존 테이블 소유 역할로** (아래 "071 적용 역할"). 직전에 `database/sql` 번호 충돌과 이전 071 미적용을 다시 확인한다.
6. 앱 역할 권한과 strict 스키마 확인: 5개 맛집 표 소유자, 앱 역할 표·시퀀스 권한, **앱 역할 접속으로**
   `python -m backend.scripts.check_deploy_schema` (`/etc/playmate/api.env`의 `DB_*`)가 `071`까지 통과. 슈퍼유저로만 통과한 것은
   앱 역할 검증이 아니다.
7. main 병합 → 자동 Backend 배포. 병합 직전 다시 마이그레이션 번호 충돌을 확인한다.
8. 서비스 기동, `/health/db`·`/health/schema` 확인. 배포 SHA(`DEPLOYED_SHA`, `/opt/playmate`의 `git rev-parse HEAD`)가 리뷰·승인한
   커밋을 포함하는지 확인한다. **이때부터 적재 전까지 맛집 목록은 비어 있다** (로그인 사용자에게 빈 목록).
9. 승인 원본·승인 파일 전송.
10. 파일 SHA-256과 운영 자원 확인 (메모리·디스크·다른 배치). 미달이면 중단한다.
11. 적재 전용 역할 생성·권한 부여(관리자) 뒤 출처별 dry-run과 `--preflight` (`ready_for_initial_load`).
12. 사용자 별도 승인: 출처별 승인 파일 해시와 건수(292·81).
13. `/opt/playmate`의 배포 코드로 출처별 INITIAL `--execute` (출처마다 새 `--report`).
14. 출처별 결과 확인 (`applied`, `inserted` 292·81, 이력 `INITIAL` 각 1건, `source_snapshot_at` NULL). exit 3·4나 부분 성공이면
    위 "부분 성공·장애 복구".
15. 실제 API(목록·상세·후기·스크랩)·회원 탈퇴와 Frontend E2E.
16. 임시 권한·파일 정리: 적재 역할 `NOLOGIN`(또는 권한 회수·삭제), 비밀번호 `unset`, EC2 사본·S3 임시 객체·임시 IAM 권한 삭제.

### 071 적용 역할

071에는 GRANT가 없다. 앱 역할(이전 확인 기준 `playmate_app`, 실제 소유자는 2단계에서 확인)이 소유하지 않은 맛집 표는 앱 역할의
`information_schema`에 보이지 않아 strict 기동 검사가 "테이블 없음"으로 실패하고 Backend 전체가 뜨지 않는다 (로컬 재현). 회원 탈퇴의
스크랩 삭제도 실패한다. 그래서 관리자 세션에서 소유 역할로 바꿔 적용한다. 071은 자체 `BEGIN … COMMIT`과 `SET LOCAL`만 쓰므로
세션 단위 `SET ROLE`이 파일 전체에 적용된다.

```bash
# 관리자 역할로 접속한 psql 세션에서 (소유 역할 이름은 2단계 확인 값)
psql -X -v ON_ERROR_STOP=1 -d playmate -c 'SET ROLE playmate_app' -f database/sql/071_restaurants.sql
```

- 적용 전 확인: `SELECT tablename, tableowner FROM pg_tables WHERE schemaname='public' AND tablename IN ('members','posts');`,
  `SELECT has_schema_privilege('playmate_app', 'public', 'CREATE');`. CREATE가 없으면 진행하지 않고 DBA가 결정한다
  (DB 전체의 소유권·PUBLIC 권한을 일괄 변경하지 않는다).
- 적용 후 확인: 5개 맛집 표 소유자가 앱 역할인지, 앱 역할 권한(`docs/RESTAURANT_API_GUIDE.md` 7절 5단계), 앱 역할 접속의
  `check_deploy_schema`, 테스트 계정 회원 탈퇴의 `restaurant_scraps` 삭제.
- 적재 전용 역할 권한(`loader_grants`)은 관리자가 별도로 부여한다 (앱 소유 표에도 같은 SQL).

### 로컬에서 검증한 것과 운영에서 확인할 것

| 로컬 검증 완료 (일회용 DB·일회용 비슈퍼유저 역할) | 운영에서만 확인 가능 |
|---|---|
| 결과 분류: 보고서 경로 사전 거부, 커밋 후 보고서·fsync 실패(exit 3), COMMIT 전 DB 오류·서버 거부 COMMIT(aborted), COMMIT 응답 유실(exit 4)과 `--preflight` 복구, 부분 성공 재시도 | 운영 디스크·권한에서의 보고서 쓰기 |
| 슈퍼유저 소유 071 + 권한 없는 앱 역할의 strict 검사 실패, `SET ROLE` 적용 시 통과와 API·탈퇴 작업 권한 | 운영 `playmate_app` 소유권·권한과 `check_deploy_schema` |
| 문서의 권한 SQL만 준 역할로 INITIAL 적재 성공, 기존 코어 정책(빈 출처·재처리·다른 승인 파일 거부·롤백) 동일 | EC2의 실제 연결(루프백 5432·SSL·`playmate`) 성공 |
| 그 역할의 DELETE·UPDATE·TRUNCATE·가격 컬럼 INSERT·다른 표 쓰기·DDL·setval 실패 | 운영 `playmate_restaurant_loader` 생성과 권한 |
| 권한 과다·부족 15종·슈퍼유저·071 미적용/이전 구조·카테고리·외래키 누락 거부 | 최종 071 적용 결과와 `schema_check` |
| 리허설 컨테이너(55432·SSL 꺼짐)가 운영 대상으로 인정되지 않음, SSL 미지원 서버 접속 거부 | EC2 자원, uv·pyproj 설치, 파일 전송 |
| 실제 원본 두 개의 운영 dry-run (해시·건수·시간·메모리) | 운영 적재 결과·API·Frontend |
