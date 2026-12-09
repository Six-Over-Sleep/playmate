# 맛집 원본 데이터 적재 가이드 (Issue #228)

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

> **7-1단계 스키마 전환.** 아래 적재 절차는 구버전 카카오 스키마의 기록이다. 개정 071은
> 일반·휴게 인허가의 `(source_kind, source_record_id)`를 사용한다. 현재 적재 스크립트와
> 맛집 API의 카카오 ID 의존 코드는 후속 단계에서 전환한다. 개정 071에서 아래 적재 절차를 사용하지 않는다.

개정 스키마의 `source_record_id`는 문자열이며, 관측한 22자 관리번호 외의 향후 형식도 수용하도록
64자로 제한한다. `source_modified_at`은 행 최종수정일자, `source_updated_at`은 행 데이터갱신일자,
`source_snapshot_at`은 공급기관이 명시한 스냅샷 기준 시각, `source_collected_at`은 실제 수집 시각이다.
공급기관 기준 시각을 모르면 스냅샷 시각은 NULL로 둔다. 출처별 마지막 적용 파일과 해시 추적은
적재 설계 단계에서 결정한다.

정상 인허가에는 `LICENSE_DIRECT`, 원본 상태 코드 `01/01`, 폐업일 공란이 필요하다.
`UNVERIFIED`는 상태 근거가 누락·상충하거나 해석되지 않은 행을 보존할 때 사용하며, 조회 공개 대상에서
제외된다. `CLOSED`는 `HIDDEN`만 허용한다.

`database/scripts/import_restaurants.py`로 음식점 원본 `restaurants.csv`를 검증하고 `public.restaurants`(`database/sql/071_restaurants.sql`)에 반복 적재하는 방법이다.
API 계약은 [RESTAURANT_API_GUIDE.md](RESTAURANT_API_GUIDE.md)를 기준으로 한다.

> **운영 DB 적용 금지.** 외부(카카오) 데이터 이용 허가가 아직 확인되지 않았다.
> 이 스크립트는 실제 원본을 **dry-run(읽기 전용 검증)** 으로만 처리하고, `--apply`는 로컬 테스트 DB에 **가상 데이터**만 적재한다.
> 운영 적재 경로는 코드에 없다. 이용 허가 확인 뒤 별도 코드 변경·리뷰로 추가한다.

## 1. 원본 파일

- 위치: 저장소 **밖** (예: `C:\dev\project\restaurant-source\restaurant_data.zip`). 저장소에 복사하거나 압축을 풀지 않는다.
- 스크립트는 ZIP 안의 `restaurants.csv` 하나만 메모리로 읽는다. 다른 CSV(외부 리뷰·이미지)는 열지 않는다.
- 형식: UTF-8(BOM 허용) CSV, 23개 컬럼, 수집일 2026-10-05.

## 2. CLI 사용법

```powershell
# dry-run (기본): 파일 읽기·파싱·검증·매핑·통계만. DB 모듈을 불러오지도 않는다.
python database/scripts/import_restaurants.py --input C:\dev\project\restaurant-source\restaurant_data.zip

# 오류 상세 출력 개수 조절 (기본 20)
python database/scripts/import_restaurants.py --input <zip|csv> --show-errors 100

# 가상 데이터 로컬 적재 (로컬 테스트 DB + 가상 ID 대역만 허용)
$env:PLAYMATE_LOCAL_TEST_DB_URL = "postgresql://<user>:<password>@127.0.0.1:<port>/<이름에 test 포함>"
python database/scripts/import_restaurants.py --input <synthetic.csv> --apply
```

종료 코드: `0` 성공, `1` 검증 오류·적재 거부·적재 실패(롤백), `2` 인자 오류.

### dry-run 출력 예 (실제 원본, 2026-12-09 실행)

```
입력 행 6728건: 검증 성공 6728건, 실패 0건 (오류 0개), 중복 장소 ID 0개
카테고리: 한식(KOREAN) 1606, 중식(CHINESE) 524, 일식(JAPANESE) 271, 양식(WESTERN) 205, 분식(SNACK) 463, 카페(CAFE) 1389, 회식(GROUP_DINING) 1479, 기타(ETC) 791
영업 상태: LICENSE_ACTIVE 347, CLOSED 13, UNVERIFIED 6368
검증 결과: MATCHED 360, LOW_CONFIDENCE 209, NOT_FOUND 6159 (LOW_CONFIDENCE 폐업일 후보 118건은 UNVERIFIED로 유지)
초기 공개 후보(신규 INSERT 시 VISIBLE: 1000m 이내 + LICENSE_ACTIVE) 124건: 한식 35, 카페 32, 회식 17, 기타 13, 분식 12, 중식 8, 일식 5, 양식 2
선택 값 누락(NULL 저장): road_address 0, verified_at 0
저장하지 않는 컬럼 10개: restaurant_id, phone, price_range, recommended_menu, business_hours, source_url, kakao_rating, kakao_review_count, license_no, verification_source
dry-run: DB 접속 없음, DB 쓰기 없음. 저장은 --apply (로컬 테스트 DB + 가상 데이터만).
```

## 3. `--apply` 안전장치

1~6번은 DB 접속 **전에**, 7번은 접속 직후 쓰기 전에 검사하며, CLI 옵션으로 끌 수 없다.

| 순서 | 검사 | 실패 시 |
|---|---|---|
| 1 | 입력 검증 오류 0건 | "DB에 접속하지 않았습니다" |
| 2 | `PLAYMATE_LOCAL_TEST_DB_URL`만 사용 (`.env`의 `DB_*`는 읽지 않음) | 적재 거부 |
| 3 | 문자열 1차 확인: `postgresql://`, 호스트 `127.0.0.1` / `localhost` / `::1`, DB 이름에 `test`, URL 쿼리는 `sslmode`·`connect_timeout`·`application_name`만 (`?host=`, `?hostaddr=`, `?service=`, `?dbname=` 등 차단) | 적재 거부 |
| 4 | **libpq 파서(`psycopg2.extensions.parse_dsn`) 기준 확인**: 접속하지 않고 환경변수도 섞지 않는 해석 결과로 호스트가 **정확히 하나**의 로컬 호스트인지, 포트가 숫자 하나인지, DB 이름에 `test`가 있는지, 허용 키(`host`·`port`·`dbname`·`user`·`password` + 3번의 쿼리 키)만 있는지 본다. 다중 호스트(`127.0.0.1:1,<원격>:5432`, 첫 호스트가 루프백이어도), `%2C` 인코딩 쉼표, 다중 포트가 여기서 걸린다 | 적재 거부 |
| 5 | 서비스 설정 차단: 환경변수 `PGSERVICE`·`PGSERVICEFILE`이 있으면 접속하지 않는다 (서비스 파일은 다른 접속 설정을 끼워 넣을 수 있다) | 적재 거부 |
| 6 | **모든 장소 ID가 가상 대역** `^999999[0-9]{10,14}$` (16~20자리) | 적재 거부 |
| 7 | 접속 후 확인 (아래) | 연결 닫음, 쓰기 없음 |

**명시적 접속 파라미터**: URL 문자열을 드라이버에 그대로 넘기지 않고, 4번에서 검증한 `host`·`hostaddr`(루프백 IP: `127.0.0.1`/`localhost` → `127.0.0.1`, `::1` → `::1`)·`port`·`dbname`을 직접 넘긴다.
libpq는 명시된 값에 환경변수를 쓰지 않으므로 `PGHOST`·`PGHOSTADDR`·`PGPORT`·`PGDATABASE`가 접속 대상을 바꾸지 못한다. 이름 해석(DNS·hosts)도 쓰지 않는다. 프로세스 환경변수는 바꾸지 않는다.

**접속 후 확인 (7번)**: libpq가 연 소켓의 실제 상대 주소·포트(`getpeername`)가 검증한 루프백 주소·포트와 같은지, `current_database()`가 검증한 DB 이름과 같은지 확인한다. 다르면 아무 SQL도 쓰지 않고 연결을 닫는다 (`적재 거부: … (접속 후 확인 실패 → 연결 닫음, DB 쓰기 없음)`).
- psycopg2 2.9의 `connection.info`에는 `hostaddr`가 없고 `info.host`는 설정값을 돌려줄 뿐이라 실제 연결 증거로 쓰지 않는다.
- 서버 쪽 `inet_server_addr()`는 Docker 포트 포워딩(NAT)에서 컨테이너 주소가 나오므로 쓰지 않는다. 클라이언트 쪽에서는 Docker 로컬 포트도 루프백이다.
- 접속 후 확인은 2차 방어이며, 원격 주소는 1~5번에서 접속 시도 전에 막는 것이 원칙이다.

- 6번이 실제 원본 적재를 막는 핵심 장치다. 실제 카카오 장소 ID(현재 원본은 최대 10자리)는 이 대역에 들어오지 않는다.
- **가상 ID 정규식과 로컬 DSN 제한은 "실수로 실제 원본을 넣지 않게 하는 기술적 방어 장치"다. 데이터 이용 권한을 보증하지 않는다.**
  이용 허가는 코드 밖에서(데이터 제공처와의 확인) 결정할 일이며, 정규식·파일 이름·CLI 플래그 어느 것도 허가 여부를 나타내지 않는다.
- 1~6번은 모두 DB 접속 **전에** 실행된다. 단위 테스트는 접속 함수가 호출되면 실패하도록 바꿔 끼워 이를 확인한다
  (검증 오류, 실제 형식 ID, 실제 원본 ZIP, 원격·운영 이름·`?host=`·`?hostaddr=` DSN, 다중 호스트·인코딩 우회·다중 포트,
  `PGSERVICE`·`PGSERVICEFILE`, `.env` `DB_*`만 있는 경우). 가짜 드라이버로 명시적 파라미터 전달과 접속 후 불일치(주소·포트·DB 이름) 시
  쓰기 없이 연결을 닫는 것을 확인하고, 로컬 컨테이너 통합 테스트로 `PGHOSTADDR`·`PGHOST`·`PGPORT`·`PGDATABASE`를 다른 값으로 둬도
  검증한 임시 DB에만 적재되는 것과, 두 번째 호스트가 실제 임시 DB인 다중 호스트 URL이 접속 없이 거부되는 것을 확인한다 (원격 접속 테스트 없음).
- 오류 메시지에는 접속 정보(비밀번호·URL)를 출력하지 않는다.

## 4. 원본 컬럼 매핑 (허용 목록)

| 원본 컬럼 | DB 컬럼 | 처리 |
|---|---|---|
| `external_place_id` | `kakao_place_id` | 숫자 1~20자리, 파일 내 중복 금지. 앞뒤 공백도 오류 |
| `category_name` | `category_code` | 한식→KOREAN, 중식→CHINESE, 일식→JAPANESE, 양식→WESTERN, 분식→SNACK, 카페→CAFE, 회식→GROUP_DINING, 기타→ETC. 그 외 오류 |
| `restaurant_name` | `name` | 앞뒤 공백 제거, 비면 오류, 100자 초과 오류 |
| `road_address` | `road_address` | 공백만이면 NULL, 200자 초과 오류 |
| `latitude` / `longitude` | 같은 이름 | 유한한 실수, -90~90 / -180~180 (NaN·Infinity 오류) |
| `distance_meter` | `distance_m` | 0 이상 정수 (음수·소수 오류) |
| `walking_minutes` | `walk_minutes` | 1~32767 정수, `max(1, ceil(distance_meter / 67))`와 같아야 함 (직선거리 기준 추정) |
| `verification_note` | `verification_result`, `closed_date` | 형식 `결과 / score=… / distance=…m / closed=YYYYMMDD` 파싱. 메모 원문은 저장하지 않음 |
| `restaurant_status` | (저장 안 함) | `HIDDEN`/`CLOSED`만 허용. 상태 일관성 검사에만 사용 |
| `verified_at` | `verified_at` | `YYYY-MM-DD HH:MM:SS`, 비면 NULL |
| `source_collected_at` | `source_collected_at` | `YYYY-MM-DD HH:MM:SS`, **필수** |
| `source_name` | (저장 안 함) | `KAKAO`여야 함 (장소 ID가 카카오 ID인지 확인) |

저장하지 않는 컬럼: `restaurant_id`(원본 일련번호), `phone`, `license_no`, `kakao_rating`, `kakao_review_count`, `source_url`, `verification_source`, 그리고 **가격대·추천 메뉴·영업시간**(`price_range`, `recommended_menu`, `business_hours`, 카카오 내부 JSON 수집값이라 이용 허가 전 제외). 헤더에 모르는 컬럼(예: `raw_json`)이 있어도 읽지 않는다.

## 5. 상태 매핑

| 검증 결과 | 폐업일 | business_status | 원본 restaurant_status |
|---|---|---|---|
| MATCHED | 없음 | LICENSE_ACTIVE | HIDDEN이어야 함 |
| MATCHED | 있음 | CLOSED | CLOSED여야 함 |
| LOW_CONFIDENCE | 없음/있음 | UNVERIFIED (폐업일은 참고용으로 `closed_date`에 보존) | HIDDEN이어야 함 |
| NOT_FOUND | 없음 | UNVERIFIED | HIDDEN이어야 함 |

- 원본 `CLOSED` ⇔ (MATCHED + 폐업일)이 어긋나면 `status_conflict` 검증 오류다. 자동으로 승격·강등하지 않는다.
- LOW_CONFIDENCE의 폐업일(현재 원본 118건)은 폐업 확정 근거가 아니다.
- `LICENSE_ACTIVE`는 인허가 검증 결과일 뿐 현재 영업 중임을 보장하지 않는다.

## 6. 공개(visibility) 정책

사용자에게 보이는 조건은 `visibility = 'VISIBLE' AND business_status = 'LICENSE_ACTIVE'` **두 조건 모두**다 (후속 Repository에서 강제).

| 상황 | visibility 처리 |
|---|---|
| 신규 INSERT | `distance_m <= 1000` + `LICENSE_ACTIVE` → `VISIBLE`, 그 외 `HIDDEN` |
| 기존 행 재적재 (기본) | **운영자 공개 설정 보존** (바꾸지 않음) |
| **예외: 최신 데이터에서 폐업 확정(CLOSED)** | **`HIDDEN`으로 변경** (UPDATE·refreshed 경로 모두) |
| 폐업 후 다시 `LICENSE_ACTIVE` | `HIDDEN` 유지. **자동 재공개 금지** |
| `UNVERIFIED`가 됨 | 저장된 visibility 유지 (공개 조건 불충족이라 보이지 않음) |
| `UNVERIFIED` → 다시 `LICENSE_ACTIVE` | 저장된 visibility에 따름 (기존 VISIBLE이면 다시 보임) |
| 운영자가 `HIDDEN`으로 설정 | 어떤 자동 적재에서도 `VISIBLE`로 바뀌지 않음 |

- **CLOSED와 UNVERIFIED의 차이**: CLOSED는 공공데이터 대조가 신뢰도 높게 일치(MATCHED)하고 폐업일이 있는 **폐업 확정**이다.
  UNVERIFIED는 대조 실패·낮은 신뢰도로 **확인하지 못한 상태**일 뿐 폐업 근거가 아니다. 그래서 CLOSED만 공개 설정을 숨김으로 바꾸고,
  UNVERIFIED는 운영자 설정을 그대로 두고 공개 조건(LICENSE_ACTIVE)으로만 가린다.
- 폐업 숨김은 **최신성 검사를 통과한 데이터에만** 적용된다. 오래된 CLOSED 데이터(stale)는 최신 LICENSE_ACTIVE 음식점을 숨기지 않는다.
  같은 시각에 내용이 다르면 기존 정책대로 전체 롤백한다.
- 같은 시각·같은 내용 재적재(변경 없음)는 쓰기를 하지 않는다. 따라서 CLOSED인데 VISIBLE인 예외 행(운영자 수동 변경 등)은
  같은 파일을 다시 넣어서는 바뀌지 않고, **더 최신 수집 데이터가 들어올 때** refreshed 경로에서 HIDDEN이 된다. 그 사이에도 CLOSED라서 보이지 않는다.
- 적재가 쓴 행 중 CLOSED + VISIBLE이 남으면 정책 우회로 보고 전체 롤백한다 (커밋 전 확인).
- `visibility`를 `VISIBLE`로 바꾸는 SQL은 적재 스크립트에 없다.
- **폐업 업체의 수동 재공개는 후속 운영 절차가 필요하다.** 승인 절차·관리자 기능은 아직 없다 (이번 단계에서 만들지 않음).

| 시나리오 | 결과 | 테스트 |
|---|---|---|
| A. VISIBLE → 최신 CLOSED | HIDDEN, 통계 "폐업으로 숨김 처리 1건" | `test_scenario_a_b_…` |
| B. 폐업 후 최신 LICENSE_ACTIVE | HIDDEN 유지, 비공개 | `test_scenario_a_b_…` |
| C. VISIBLE → UNVERIFIED | VISIBLE 저장, 비공개 | `test_scenario_c_d_…` |
| D. UNVERIFIED → 최신 LICENSE_ACTIVE | 다시 공개 | `test_scenario_c_d_…` |
| E. 운영자 HIDDEN → (CLOSED/UNVERIFIED/바로) LICENSE_ACTIVE | HIDDEN 유지 | `test_scenario_e_…` |
| F. 오래된 CLOSED 데이터 | 건너뜀, VISIBLE·공개 유지 | `test_scenario_f_…` |
| G. CLOSED 재수집(refreshed), CLOSED+VISIBLE 예외 행 | HIDDEN 유지 / 예외 행은 HIDDEN으로 | `test_scenario_g_…` |
| H. 상태 변경 후 후기·스크랩·PK·상세 정보 | 유지 | `test_scenario_h_…` |
| I. 폐업 숨김 뒤 단계에서 실패 | visibility 포함 전체 롤백 | `test_scenario_i_…` |

## 7. UPSERT · 데이터 보존

`INSERT ... ON CONFLICT (kakao_place_id) DO UPDATE`, 파라미터 바인딩(`execute_values`)만 사용한다.

| 항목 | 동작 |
|---|---|
| restaurant_id · created_at | 유지 |
| 수강생 후기 · 스크랩 | 유지 (음식점 행을 지우지 않으므로 FK 그대로) |
| visibility | 유지. 예외: 최신 CLOSED이면 HIDDEN (§6) |
| 가격대 · 추천 메뉴 · 영업시간 | INSERT·UPDATE 모두 컬럼을 건드리지 않음 → 기존 값 보존, 신규는 NULL |
| 원본에서 빠진 음식점 | 삭제하지 않음 |
| 내용 컬럼 (바뀌면 UPDATE) | category_code, name, road_address, latitude, longitude, distance_m, walk_minutes, business_status, verification_result, closed_date |
| 수집 메타데이터 | verified_at, source_collected_at (내용이 같아도 더 최신이면 갱신) |

### 최신 데이터 보호 · 반복 적재

| 컬럼 | 의미 |
|---|---|
| `source_collected_at` | 원본을 **마지막으로 수집·확인한 시각**. 최신 데이터 보호의 기준 |
| `verified_at` | 원본의 인허가 검증 시각 (원본에서는 `source_collected_at`과 같다). 수집 메타데이터로 취급 |
| `updated_at` | **실질적인 음식점 정보(내용 컬럼) 또는 폐업 숨김으로 공개 상태가 DB에서 바뀐 시각.** 재검증만으로는 바뀌지 않는다 |

| 입력 수집 시각 vs 기존 | 내용 | 처리 | 통계 |
|---|---|---|---|
| 기존 행 없음 | — | INSERT | 신규 INSERT |
| 입력 < 기존 | 상관없음 | 건너뜀 (덮어쓰지 않음) | 오래된 데이터 건너뜀 |
| 입력 = 기존 | 모두 같음 | UPDATE 안 함 (물리 쓰기 없음) | 변경 없음 |
| 입력 = 기존 | 다름 (verified_at 포함) | **모호한 충돌 → 적재 전체 중단·롤백** | — |
| 입력 > 기존 | 내용 같음 | 재검증: `source_collected_at`·`verified_at`만 갱신, `updated_at` 유지 (CLOSED인데 VISIBLE이면 HIDDEN + `updated_at` 갱신) | 수집 시각 갱신(refreshed) |
| 입력 > 기존 | 내용 다름 | 내용·수집 메타데이터 갱신, `updated_at` = 현재 시각, CLOSED이면 visibility = HIDDEN | 변경 UPDATE |

**동일 데이터 재적재 vs 최신 재검증**: 같은 파일을 다시 넣으면(같은 수집 시각) 아무것도 쓰지 않는다. 같은 내용이라도 **더 나중에 다시 수집한** 파일이면
"이 시점까지 정보가 유효했다"는 사실을 남기기 위해 수집 시각을 올린다(refreshed).

**수정 이력 (2단계 검수)**: 처음 구현은 "더 최신 + 내용 같음"을 변경 없음으로 처리해 수집 시각을 올리지 않았다. 그러면
T1 A 적재 → T3 같은 A 재수집(수집 시각 T1 유지) → 뒤늦게 T2 B 적재 순서에서 B(T2 > T1)가 최신 정보 A(T3 확인)를 덮어쓴다.
예: T3에 다시 확인한 폐업(CLOSED)을 T2의 과거 인허가 결과(LICENSE_ACTIVE)가 덮어써 폐업 업체가 다시 조회 대상이 된다.
통합 테스트 `test_out_of_order_older_data_after_same_content_recheck_is_stale`, `test_older_license_result_cannot_overwrite_newer_closed_result`가
수정 전 코드에서 실패하는 것을 확인한 뒤 수정했다.

- `source_collected_at`은 NOT NULL이다. 입력에 없으면 검증 오류(`required`)로 DB에 접속하지 않는다.
- Python 분류(`classify`)와 SQL 조건이 같은 정책을 구현한다.
  - 신규·UPDATE: `INSERT ... ON CONFLICT DO UPDATE ... WHERE 기존 < 입력 AND (내용) IS DISTINCT FROM (입력 내용)`, `updated_at = CURRENT_TIMESTAMP`
  - refreshed: `UPDATE ... SET verified_at, source_collected_at ... WHERE 기존 < 입력 AND (내용) IS NOT DISTINCT FROM (입력 내용)` (`updated_at`은 폐업 숨김으로 VISIBLE → HIDDEN이 될 때만 갱신)
  - 두 경로 모두 `visibility = CASE WHEN 입력 business_status = 'CLOSED' THEN 'HIDDEN' ELSE 기존 visibility END`
  - 통계 "폐업으로 숨김 처리 N건"은 UPDATE·refreshed 중 기존 VISIBLE → HIDDEN이 된 행 수(잠금 아래 읽은 기존 visibility로 계산)
  - 잠금 아래 `SELECT ... FOR UPDATE`로 읽은 값으로 분류하고, 두 SQL의 `WHERE`로 한 번 더 막는다. 계획 건수(신규/UPDATE/refreshed)와
    `RETURNING` 건수가 다르면 전체 롤백한다. 롤백된 실행은 성공 건수로 보고하지 않는다 ("반영 0건").
- 071에는 `updated_at` 자동 갱신 트리거가 없다 (확인). 그래서 refreshed UPDATE에서 `updated_at`을 SET하지 않으면 그대로 유지된다.
  나중에 테이블에 updated_at 트리거를 추가하면 refreshed도 updated_at을 바꾸게 되므로 이 정책을 다시 확인해야 한다.

## 8. 트랜잭션 · 동시 실행

- 전체 입력 검증 → (통과 시) 접속 → 한 트랜잭션: 잠금 → 071 적용 확인 → 기존 행 조회 → 분류 → 500행 단위 UPSERT → 커밋.
- 행마다 commit하지 않는다. 도중 오류가 나면 이전 배치까지 모두 롤백되고 "반영 0건"으로 보고한다.
- 동시 실행: `pg_try_advisory_xact_lock(740228001)`을 **기다리지 않고** 시도한다. 다른 적재가 실행 중이면 즉시 실패(종료 코드 1)하며 DB는 바뀌지 않는다. 끝난 뒤 다시 실행한다.
  - 트랜잭션 범위 잠금이라 커밋·롤백·예외·연결 종료 때 자동으로 풀린다.
  - 키 740228001은 뉴스(740014001)·채용공고(740014020) 적재 키와 겹치지 않는다.

### 다중 배치 · 규모 테스트 (가상 데이터 6,728행)

실제 원본과 같은 6,728행을 **가상 데이터로 생성**해 PostgreSQL 18.7(노트북 로컬 Docker)에서 확인했다. 500행 배치 14개.

| 항목 | 결과 |
|---|---|
| 전체 신규 적재 | 신규 INSERT 6,728건, 행 수 6,728 = 서로 다른 장소 ID 6,728 (중복 없음) |
| 같은 파일 반복 적재 | 변경 없음 6,728건, 전체 행 md5 체크섬 동일 |
| 더 최신 수집 시각·같은 내용 | refreshed 6,728건 |
| 세 번째 배치(1,201번째 행)에서 강제 오류 | 0행 (앞의 1,000행도 롤백). IDENTITY 시퀀스 값으로 앞 배치가 실제 실행됐음을 확인 |
| 기존 6,728행 갱신 중 13번째 배치에서 강제 오류 | 체크섬 동일, 바뀐 이름 0건 (1~12번째 배치 UPDATE 모두 롤백) |
| 실행 시간 (참고) | 신규 1.26s, 동일 재적재 0.96s, refreshed 1.66s (CSV 검증 포함, 노트북 기준) |

실행 시간은 노트북 테스트 환경의 참고값이며 운영 성능을 보장하지 않는다.

## 9. 오류 대응

| 출력 | 원인 | 조치 |
|---|---|---|
| `입력 오류: ...` | 파일 없음, UTF-8 아님, 필수·중복 헤더, ZIP 구성 | 원본 파일 확인 (DB 접속 없음) |
| `line N \| 장소 ID … \| 필드 \| 코드` | 행 단위 검증 오류. 형식이 잘못된 ID는 `-`로 표시 | 원본을 고친 뒤 다시 dry-run. 스크립트는 값을 임의 보정하지 않는다 |
| `적재 거부: ... (DB 접속 없음, DB 쓰기 없음)` | `--apply` 접속 전 안전장치 | DB 접속·쓰기 없음 |
| `적재 거부: ... (접속 후 확인 실패 → 연결 닫음, DB 쓰기 없음)` | 실제 연결 주소·포트·DB 이름이 검증한 값과 다름 | 쓰기 없이 연결 닫음. 주소·환경(프록시·포트 포워딩) 확인 |
| `적재 실패: 수집 시각이 같은데 내용이 다른...` | 같은 시점 데이터 충돌 | 어느 쪽이 맞는지 확인 후 새 수집 시각으로 다시 수집 |
| `적재 실패: 다른 맛집 적재가 실행 중...` | 잠금 경합 | 다른 적재가 끝난 뒤 재실행 |
| `적재 실패: <오류 유형> → 롤백` | DB 오류 | 전체 롤백됨. 오류 유형 확인 |

오류 코드: `required`, `invalid_format`, `too_long`, `unknown_category`, `not_number`, `not_finite`, `out_of_range`, `negative`, `not_integer`, `walk_minutes_mismatch`, `invalid_datetime`, `invalid_closed_date`, `inconsistent_note`, `unknown_status`, `status_conflict`, `unexpected_source`, `duplicate_in_file`, `column_count`.
로그에는 행 번호·장소 ID·필드·코드만 출력하고, 외부 후기 본문·전화번호 등은 출력하지 않는다.

## 10. 테스트

```powershell
cd backend
# 단위 (DB 없음)
uv run --with pytest==8.3.4 python -m pytest tests/test_restaurant_import_228.py -q
# 실제 원본 dry-run 비교 포함 (읽기 전용, 선택)
$env:PLAYMATE_RESTAURANT_SOURCE_ZIP = "C:\dev\project\restaurant-source\restaurant_data.zip"
# PostgreSQL 통합 (로컬 일회용 DB에 임시 데이터베이스를 만들고 지움)
$env:PLAYMATE_LOCAL_TEST_DB_URL = "postgresql://<user>:<password>@127.0.0.1:<port>/<이름에 test 포함>"
uv run --with pytest==8.3.4 python -m pytest tests/integration/test_postgres_restaurant_import_228.py -q
```

통합 테스트는 `restaurant_import_test_<무작위>` 데이터베이스를 만들어 071을 적용하고, 끝나면 `DROP DATABASE ... WITH (FORCE)` 후 삭제를 확인한다. 가상 데이터만 쓴다.

## 11. 향후 운영 적용 전 확인 사항

1. 외부 데이터 이용 허가 (장소 ID·이름·주소·좌표, 그리고 별도로 가격대·추천 메뉴·영업시간)
2. 허가 후 운영 적재 경로 추가: 대상 DB 확인 방식, 가상 ID 대역 검사 대체, 리뷰
3. 운영 PostgreSQL 버전과 071 적용 여부 (`/health/schema` 등록은 Router 단계)
4. 초기 공개 후보 124건 중 술집 성격·분류 오류 의심 업체 검토 (운영자가 visibility로 조정)
5. 운영 DB 백업 후 적용, 적용 전 dry-run 통계와 기대값 비교
6. 상세 정보 적재를 허가받으면: 상세 정보가 비어 있는 입력이 기존 값을 NULL로 덮지 않는 규칙 유지
7. 폐업 업체 수동 재공개 운영 절차·관리자 기능 마련 (§6)

### 현재까지 검증하지 못한 사항

- 실제 원본의 DB 적재 (금지, dry-run만 수행)
- 운영 PostgreSQL 버전·환경에서의 동작과 성능
- 운영 DB의 기존 데이터와 섞인 상태에서의 적재 (운영에 맛집 데이터가 아직 없음)
- 앱(후속 Repository·관리자 기능)이 적재와 동시에 같은 행을 수정하는 경우: 적재는 `FOR UPDATE`로 행을 잠그지만 앱 쪽 동작은 아직 없다
