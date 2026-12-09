"""교육장 주변 음식점 원본 restaurants.csv를 검증하고 public.restaurants(database/sql/071_restaurants.sql)에 적재한다 (Issue #228).

    python database/scripts/import_restaurants.py --input <restaurant_data.zip | restaurants.csv>           # dry-run (DB 접속 없음)
    python database/scripts/import_restaurants.py --input <synthetic.csv> --apply                         # 로컬 테스트 DB에만 저장

dry-run (기본)
- 파일 읽기 · CSV 파싱 · 유효성 검증 · 상태/카테고리 매핑 · 초기 공개 후보 계산 · 통계 출력만 한다. DB 모듈을 불러오지도 않는다.
- ZIP을 주면 압축을 풀지 않고 안의 restaurants.csv만 메모리로 읽는다.

--apply (이번 단계의 안전장치)
- 외부 데이터(카카오) 이용 허가가 확인되지 않았으므로 **실제 원본은 어떤 DB에도 적재하지 않는다**.
  1. 대상 DB는 PLAYMATE_LOCAL_TEST_DB_URL만 쓴다 (.env의 DB_*·운영·공유 DB는 읽지도 않는다).
     접속 전: 주소를 libpq 파서(psycopg2 parse_dsn)로 해석해 **단일** 로컬 호스트(127.0.0.1/localhost/::1)·단일 포트·
     DB 이름에 test·허용된 파라미터만 있을 때 통과한다 (다중 호스트·%2C 인코딩 우회·hostaddr/service 지정은 거부).
     접속은 URL 문자열이 아니라 검증한 명시적 파라미터(host·hostaddr=루프백 IP·port·dbname)로 하므로
     PGHOST·PGHOSTADDR·PGPORT·PGDATABASE 환경변수가 대상을 바꾸지 못한다. 접속 설정을 끼워 넣을 수 있는
     PGSERVICE·PGSERVICEFILE이 설정돼 있으면 접속하지 않는다.
     접속 후: libpq가 연 소켓의 실제 상대 주소·포트(getpeername)가 검증한 루프백 주소·포트와 같은지,
     current_database()가 검증한 DB 이름(test 포함)인지 다시 확인하고, 다르면 아무것도 쓰지 않고 연결을 닫는다.
     (서버 쪽 inet_server_addr()는 Docker NAT에서 컨테이너 주소가 나오므로 판단에 쓰지 않는다.)
  2. 모든 행의 장소 ID가 가상 데이터 대역(SYNTHETIC_PLACE_ID_PATTERN: 999999로 시작하는 16~20자리)이어야 한다.
     실제 카카오 장소 ID(현재 원본은 최대 10자리)는 이 대역에 들어오지 않으므로 실제 원본은 DB 접속 전에 거부된다.
     이 검사는 CLI 옵션으로 끌 수 없다. 이 대역은 "가상 데이터"라는 표시일 뿐 이용 허가를 뜻하지 않는다.
  운영 적재는 이용 허가 확인 뒤 별도 코드 변경·리뷰로 추가한다 (이 파일에는 운영 DB 접속 경로가 없다).

적재 정책
- 허용 목록(Allowlist)의 컬럼만 쓴다. 원본 restaurant_id·phone·license_no·kakao_rating·kakao_review_count·source_url·
  가격대·추천 메뉴·영업시간·검증 메모 원문은 저장하지 않는다. 가격대·추천 메뉴·영업시간 컬럼은 INSERT·UPDATE 모두 건드리지 않는다
  (기존에 적법하게 들어간 값이 있으면 그대로 보존).
- kakao_place_id 기준 UPSERT. restaurant_id·created_at·후기·스크랩은 유지하고, 행은 지우지 않는다.
- visibility: 신규 INSERT는 1km 이내 + LICENSE_ACTIVE → VISIBLE, 그 외 HIDDEN.
  기존 행은 운영자 설정을 보존한다. 예외로 최신성 검사를 통과한(UPDATE·refreshed) 데이터가 CLOSED(폐업 확정)이면 HIDDEN으로 바꾼다.
  이후 LICENSE_ACTIVE가 돼도 자동으로 VISIBLE로 바꾸지 않는다 (재공개는 운영 절차). UNVERIFIED는 visibility를 바꾸지 않는다.
- 기존 행과 비교 (source_collected_at 기준, 내용 = CONTENT_COLUMNS)
    입력이 더 오래됨              → 건너뜀 (stale)
    같은 시각 + 모두 같음          → 변경 없음 (UPDATE 안 함)
    같은 시각 + 다름               → 모호한 충돌: 적재 전체 중단·롤백
    입력이 더 최신 + 내용 같음     → 재검증(refreshed): source_collected_at·verified_at만 갱신, updated_at 유지
    입력이 더 최신 + 내용 다름     → UPDATE: 내용·수집 시각 갱신, updated_at = 현재 시각
  재검증 때 수집 시각을 올려 두지 않으면, 그 뒤 늦게 들어온 중간 시점(T1 < T2 < T3) 데이터가 최신 정보를 덮어쓴다.
  updated_at = 실질적인 음식점 정보가 DB에서 바뀐 시각, source_collected_at = 원본을 마지막으로 수집·확인한 시각.
  source_collected_at은 NOT NULL이며 입력에서 빠지면 검증 오류다.
- 입력 검증 오류가 한 건이라도 있으면 DB에 접속하지 않는다. 적재 중 오류는 전체 롤백한다 (행별 commit 없음).
- 동시 실행: 트랜잭션 범위 advisory lock(pg_try_advisory_xact_lock, 키 IMPORT_LOCK_KEY)을 기다리지 않고 시도해,
  다른 적재가 실행 중이면 즉시 실패한다. 커밋·롤백 때 자동으로 풀린다.
"""
from __future__ import annotations

import argparse
import csv
import io
import math
import os
import re
import sys
import zipfile
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit

# 다른 적재 스크립트(740_014_001 뉴스, 740_014_020 채용공고)와 겹치지 않는 맛집 적재 전용 키
IMPORT_LOCK_KEY = 740_228_001
BATCH_SIZE = 500
MAX_CSV_BYTES = 50 * 1024 * 1024          # ZIP 안 CSV 압축 해제 크기 상한 (현재 원본 약 2.9MB)
CSV_MEMBER = "restaurants.csv"

LOCAL_TEST_DB_ENV = "PLAYMATE_LOCAL_TEST_DB_URL"
LOCAL_HOSTS = ("127.0.0.1", "localhost", "::1")
# 접속 대상을 바꾸지 않는 쿼리 파라미터만 허용한다 (host·hostaddr·service·dbname 등은 URL 주소를 덮어쓸 수 있다)
ALLOWED_URL_PARAMS = frozenset({"sslmode", "connect_timeout", "application_name"})
# libpq가 해석한 접속 파라미터 중 허용하는 키 (hostaddr·service·options·target_session_attrs 등은 거부)
ALLOWED_DSN_KEYS = frozenset({"host", "port", "dbname", "user", "password"}) | ALLOWED_URL_PARAMS
# 허용 호스트 → 접속에 명시할 루프백 IP (hostaddr를 직접 주어 이름 해석·PGHOSTADDR의 영향을 없앤다)
LOOPBACK_HOSTADDR = {"127.0.0.1": "127.0.0.1", "localhost": "127.0.0.1", "::1": "::1"}
# 명시적 파라미터로도 막을 수 없는 libpq 서비스 설정 (다른 접속 파라미터를 끼워 넣을 수 있다)
BLOCKED_LIBPQ_ENV = ("PGSERVICE", "PGSERVICEFILE")

# 가상(테스트) 데이터 장소 ID 대역. 실제 카카오 장소 ID와 겹치지 않도록 999999로 시작하는 16~20자리로 정한다.
SYNTHETIC_PLACE_ID_PATTERN = re.compile(r"^999999[0-9]{10,14}$")

CATEGORY_CODES = {
    "한식": "KOREAN",
    "중식": "CHINESE",
    "일식": "JAPANESE",
    "양식": "WESTERN",
    "분식": "SNACK",
    "카페": "CAFE",
    "회식": "GROUP_DINING",
    "기타": "ETC",
}

# 실제 원본 헤더 기준 허용 목록 (값을 읽는 컬럼). source_name은 장소 ID가 카카오 ID인지 확인하는 데만 쓴다.
REQUIRED_COLUMNS = (
    "external_place_id",
    "category_name",
    "restaurant_name",
    "road_address",
    "latitude",
    "longitude",
    "distance_meter",
    "walking_minutes",
    "restaurant_status",
    "verification_note",
    "verified_at",
    "source_collected_at",
    "source_name",
)
EXPECTED_SOURCE_NAME = "KAKAO"
SOURCE_STATUSES = ("HIDDEN", "CLOSED")    # 원본 restaurant_status 값 (원본 파이프라인의 공개 상태, 저장하지 않음)

PUBLIC_DISTANCE_LIMIT_M = 1000
WALK_METERS_PER_MINUTE = 67
NAME_LIMIT = 100
ADDRESS_LIMIT = 200
SMALLINT_MAX = 32767
INTEGER_MAX = 2_147_483_647
TIMESTAMP_FORMAT = "%Y-%m-%d %H:%M:%S"

# 원본 verification_note 형식: "MATCHED / score=100.0 / distance=2.0m / closed=20221027"
NOTE_PATTERN = re.compile(
    r"^(?P<result>MATCHED|LOW_CONFIDENCE|NOT_FOUND)"
    r" / score=(?P<score>None|[0-9]+(?:\.[0-9]+)?)"
    r" / distance=(?P<distance>None|[0-9]+(?:\.[0-9]+)?)m"
    r" / closed=(?P<closed>None|[0-9]{8})?$"
)

# 실질적인 음식점 정보 (바뀌면 updated_at 갱신). 상세 정보·created_at은 UPSERT로 바꾸지 않고,
# visibility는 최신 CLOSED일 때 HIDDEN으로만 바뀐다 (VISIBLE로 바꾸는 경로 없음).
CONTENT_COLUMNS = (
    "category_code",
    "name",
    "road_address",
    "latitude",
    "longitude",
    "distance_m",
    "walk_minutes",
    "business_status",
    "verification_result",
    "closed_date",
)
# 수집·검증 시각 메타데이터 (원본에서는 verified_at = source_collected_at). 내용이 같아도 더 최신이면 갱신한다.
SOURCE_META_COLUMNS = ("verified_at", "source_collected_at")
MANAGED_COLUMNS = CONTENT_COLUMNS + SOURCE_META_COLUMNS
# 재검증 UPDATE의 VALUES 타입 (VALUES 목록은 타입을 알 수 없어 071 컬럼 타입으로 명시한다)
_MANAGED_SQL_TYPES = ("varchar", "varchar", "varchar", "float8", "float8", "integer", "smallint", "varchar",
                      "varchar", "date", "timestamp", "timestamp")


class InputFormatError(Exception):
    """파일 자체를 읽을 수 없는 오류 (인코딩·헤더·ZIP 구성). 행 단위 오류와 달리 즉시 중단한다."""


class ApplyRefused(Exception):
    """--apply 안전장치가 DB 접속 전에 거부함."""


class ConnectedTargetRefused(ApplyRefused):
    """접속은 됐지만 실제 연결 대상이 검증한 로컬 테스트 DB가 아니어서 쓰기 없이 연결을 닫음."""


class ImportAborted(Exception):
    """DB 비교 결과 모호한 충돌 등으로 적재 전체를 롤백함."""


@dataclass(frozen=True)
class RestaurantRow:
    line: int
    kakao_place_id: str
    category_code: str
    name: str
    road_address: str | None
    latitude: float
    longitude: float
    distance_m: int
    walk_minutes: int
    business_status: str
    verification_result: str
    closed_date: date | None
    verified_at: datetime | None
    source_collected_at: datetime

    @property
    def initial_visibility(self) -> str:
        if self.distance_m <= PUBLIC_DISTANCE_LIMIT_M and self.business_status == "LICENSE_ACTIVE":
            return "VISIBLE"
        return "HIDDEN"

    def managed_values(self) -> tuple:
        return tuple(getattr(self, column) for column in MANAGED_COLUMNS)


@dataclass(frozen=True)
class RowError:
    line: int
    place_id: str      # 형식이 올바른 ID만 표시, 아니면 "-"
    field: str
    code: str


@dataclass
class ValidationResult:
    total_rows: int = 0
    rows: list[RestaurantRow] = field(default_factory=list)
    errors: list[RowError] = field(default_factory=list)
    duplicate_place_ids: int = 0
    missing_optional: Counter = field(default_factory=Counter)
    excluded_columns: list[str] = field(default_factory=list)

    @property
    def invalid_lines(self) -> int:
        return len({error.line for error in self.errors})

    @property
    def valid_rows(self) -> int:
        return len(self.rows)


@dataclass
class ApplyReport:
    inserted: int = 0
    updated: int = 0
    refreshed: int = 0
    hidden_by_closure: int = 0      # UPDATE·refreshed 중 최신 CLOSED라서 VISIBLE → HIDDEN으로 바꾼 행 (부분집합)
    unchanged: int = 0
    skipped_stale: int = 0
    committed: bool = False


# ----------------------------------------------------------------------------------------------------------------
# 1. 파일 읽기
# ----------------------------------------------------------------------------------------------------------------
def read_source_bytes(path: Path) -> bytes:
    """ZIP이면 안의 restaurants.csv만 메모리로 읽고, CSV면 그대로 읽는다. 저장소에 풀거나 복사하지 않는다."""
    if not path.is_file():
        raise InputFormatError(f"입력 파일이 없습니다: {path}")
    if zipfile.is_zipfile(path):
        with zipfile.ZipFile(path) as archive:
            members = [info for info in archive.infolist()
                       if not info.is_dir() and info.filename.replace("\\", "/").rsplit("/", 1)[-1] == CSV_MEMBER]
            if len(members) != 1:
                raise InputFormatError(f"ZIP 안에 {CSV_MEMBER}가 정확히 1개 있어야 합니다 (발견 {len(members)}개)")
            if members[0].file_size > MAX_CSV_BYTES:
                raise InputFormatError(f"{CSV_MEMBER} 크기가 상한({MAX_CSV_BYTES} bytes)을 넘습니다")
            with archive.open(members[0]) as handle:
                data = handle.read(MAX_CSV_BYTES + 1)
    else:
        if path.suffix.lower() != ".csv":
            raise InputFormatError("입력은 .zip 또는 .csv 파일이어야 합니다")
        if path.stat().st_size > MAX_CSV_BYTES:
            raise InputFormatError(f"CSV 크기가 상한({MAX_CSV_BYTES} bytes)을 넘습니다")
        data = path.read_bytes()
    if len(data) > MAX_CSV_BYTES:
        raise InputFormatError(f"CSV 크기가 상한({MAX_CSV_BYTES} bytes)을 넘습니다")
    return data


def decode_csv(data: bytes) -> str:
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError as error:
        raise InputFormatError(f"UTF-8 인코딩이 아닙니다 (byte {error.start})") from None


# ----------------------------------------------------------------------------------------------------------------
# 2. 값 검증 도우미 (실패하면 오류 코드 문자열을 담은 ValueError)
# ----------------------------------------------------------------------------------------------------------------
def _blank_to_none(value: str) -> str | None:
    text = value.strip()
    return text or None


def _parse_finite_float(value: str, low: float, high: float) -> float:
    text = value.strip()
    if not text:
        raise ValueError("required")
    try:
        number = float(text)
    except ValueError:
        raise ValueError("not_number") from None
    if not math.isfinite(number):
        raise ValueError("not_finite")
    if not low <= number <= high:
        raise ValueError("out_of_range")
    return number


def _parse_int(value: str, high: int) -> int:
    text = value.strip()
    if not text:
        raise ValueError("required")
    if text.startswith("-") and text[1:].isdigit():
        raise ValueError("negative")
    if not re.fullmatch(r"[0-9]+", text):
        raise ValueError("not_integer")
    number = int(text)
    if number > high:
        raise ValueError("out_of_range")
    return number


def _parse_timestamp(value: str, required: bool) -> datetime | None:
    text = value.strip()
    if not text:
        if required:
            raise ValueError("required")
        return None
    try:
        return datetime.strptime(text, TIMESTAMP_FORMAT)
    except ValueError:
        raise ValueError("invalid_datetime") from None


def expected_walk_minutes(distance_m: int) -> int:
    """직선거리 기준 추정 도보시간 (실제 경로가 아님)."""
    return max(1, math.ceil(distance_m / WALK_METERS_PER_MINUTE))


def parse_verification_note(note: str) -> tuple[str, date | None]:
    """검증 메모에서 (검증 결과, 폐업일)을 얻는다. 형식이 다르거나 결과와 값이 맞지 않으면 ValueError."""
    match = NOTE_PATTERN.fullmatch(note.strip())
    if match is None:
        raise ValueError("invalid_format")
    result, score, closed = match["result"], match["score"], match["closed"]
    if result == "NOT_FOUND":
        if score != "None" or closed not in (None, "None"):
            raise ValueError("inconsistent_note")
        return result, None
    if score == "None":
        raise ValueError("inconsistent_note")     # 대조 결과가 있으면 점수도 있어야 한다
    if closed in (None, "None"):
        return result, None
    try:
        return result, datetime.strptime(closed, "%Y%m%d").date()
    except ValueError:
        raise ValueError("invalid_closed_date") from None


def map_business_status(verification_result: str, closed_date: date | None) -> str:
    """MATCHED + 폐업일 없음 → LICENSE_ACTIVE, MATCHED + 폐업일 → CLOSED, 그 외(LOW_CONFIDENCE·NOT_FOUND) → UNVERIFIED.

    LOW_CONFIDENCE의 폐업일은 폐업 확정 근거로 쓰지 않는다 (closed_date에는 참고용으로 남긴다).
    """
    if verification_result == "MATCHED":
        return "CLOSED" if closed_date is not None else "LICENSE_ACTIVE"
    return "UNVERIFIED"


# ----------------------------------------------------------------------------------------------------------------
# 3. CSV 검증
# ----------------------------------------------------------------------------------------------------------------
def validate_csv_text(text: str) -> ValidationResult:
    """전체 행을 검증한다. 행 오류는 모아서 돌려주고(조용히 버리지 않는다), 파일 구조 오류는 InputFormatError."""
    result = ValidationResult()
    reader = csv.reader(io.StringIO(text.removeprefix("﻿"), newline=""))
    try:
        header = next(reader)
    except StopIteration:
        raise InputFormatError("CSV가 비어 있습니다") from None
    except csv.Error as error:
        raise InputFormatError(f"CSV 헤더를 읽을 수 없습니다: {error}") from None
    header = [name.strip() for name in header]
    duplicated = sorted(name for name, count in Counter(header).items() if count > 1)
    if duplicated:
        raise InputFormatError(f"중복 헤더: {duplicated}")
    missing = [name for name in REQUIRED_COLUMNS if name not in header]
    if missing:
        raise InputFormatError(f"필수 헤더 누락: {missing}")
    result.excluded_columns = [name for name in header if name not in REQUIRED_COLUMNS]
    index = {name: position for position, name in enumerate(header)}

    seen_ids: dict[str, int] = {}
    duplicate_ids: set[str] = set()
    try:
        for record in reader:
            line = reader.line_num
            if not record or (len(record) == 1 and not record[0].strip()):
                continue      # 완전히 빈 줄은 데이터 행이 아니다
            result.total_rows += 1
            if len(record) != len(header):
                result.errors.append(RowError(line, "-", "*", "column_count"))
                continue
            raw = {name: record[index[name]] for name in REQUIRED_COLUMNS}
            row, errors = _validate_row(raw, line)
            if row is not None and row.kakao_place_id in seen_ids:
                duplicate_ids.add(row.kakao_place_id)
                errors.append(RowError(line, row.kakao_place_id, "external_place_id", "duplicate_in_file"))
                row = None
            if errors:
                result.errors.extend(errors)
                continue
            seen_ids[row.kakao_place_id] = line
            if row.road_address is None:
                result.missing_optional["road_address"] += 1
            if row.verified_at is None:
                result.missing_optional["verified_at"] += 1
            result.rows.append(row)
    except csv.Error as error:
        raise InputFormatError(f"CSV 파싱 오류 (line {reader.line_num}): {error}") from None
    result.duplicate_place_ids = len(duplicate_ids)
    return result


def _validate_row(raw: dict[str, str], line: int) -> tuple[RestaurantRow | None, list[RowError]]:
    errors: list[RowError] = []
    place_raw = raw["external_place_id"]
    place_ok = re.fullmatch(r"[0-9]{1,20}", place_raw) is not None
    place_label = place_raw if place_ok else "-"

    def fail(field_name: str, code: str) -> None:
        errors.append(RowError(line, place_label, field_name, code))

    def check(field_name: str, parser):
        try:
            return parser(raw[field_name])
        except ValueError as error:
            fail(field_name, str(error))
            return None

    if not place_ok:
        fail("external_place_id", "required" if not place_raw.strip() else "invalid_format")

    if raw["source_name"].strip() != EXPECTED_SOURCE_NAME:
        fail("source_name", "unexpected_source")

    category_code = CATEGORY_CODES.get(raw["category_name"].strip())
    if category_code is None:
        fail("category_name", "required" if not raw["category_name"].strip() else "unknown_category")

    name = raw["restaurant_name"].strip()
    if not name:
        fail("restaurant_name", "required")
    elif len(name) > NAME_LIMIT:
        fail("restaurant_name", "too_long")

    road_address = _blank_to_none(raw["road_address"])
    if road_address is not None and len(road_address) > ADDRESS_LIMIT:
        fail("road_address", "too_long")

    latitude = check("latitude", lambda v: _parse_finite_float(v, -90, 90))
    longitude = check("longitude", lambda v: _parse_finite_float(v, -180, 180))
    distance_m = check("distance_meter", lambda v: _parse_int(v, INTEGER_MAX))
    walk_minutes = check("walking_minutes", lambda v: _parse_int(v, SMALLINT_MAX))
    if walk_minutes is not None and walk_minutes < 1:
        fail("walking_minutes", "out_of_range")
        walk_minutes = None
    if distance_m is not None and walk_minutes is not None and walk_minutes != expected_walk_minutes(distance_m):
        fail("walking_minutes", "walk_minutes_mismatch")

    source_collected_at = check("source_collected_at", lambda v: _parse_timestamp(v, required=True))
    verified_at = check("verified_at", lambda v: _parse_timestamp(v, required=False))

    note = check("verification_note", parse_verification_note)
    business_status = None
    if note is not None:
        verification_result, closed_date = note
        business_status = map_business_status(verification_result, closed_date)
        source_status = raw["restaurant_status"].strip()
        if source_status not in SOURCE_STATUSES:
            fail("restaurant_status", "unknown_status")
        # 원본 CLOSED ⇔ MATCHED + 폐업일. 어느 쪽이든 어긋나면 자동으로 승격·강등하지 않고 오류로 보고한다.
        elif (source_status == "CLOSED") != (business_status == "CLOSED"):
            fail("restaurant_status", "status_conflict")

    if errors:
        return None, errors
    return RestaurantRow(
        line=line,
        kakao_place_id=place_raw,
        category_code=category_code,
        name=name,
        road_address=road_address,
        latitude=latitude,
        longitude=longitude,
        distance_m=distance_m,
        walk_minutes=walk_minutes,
        business_status=business_status,
        verification_result=verification_result,
        closed_date=closed_date,
        verified_at=verified_at,
        source_collected_at=source_collected_at,
    ), []


def load_and_validate(path: Path) -> ValidationResult:
    return validate_csv_text(decode_csv(read_source_bytes(path)))


# ----------------------------------------------------------------------------------------------------------------
# 4. --apply 안전장치 (DB 접속 전)
# ----------------------------------------------------------------------------------------------------------------
def require_local_test_db_url(environ=None) -> str:
    """PLAYMATE_LOCAL_TEST_DB_URL이 로컬 일회용 테스트 DB를 가리킬 때만 주소를 돌려준다. 아니면 ApplyRefused."""
    environ = os.environ if environ is None else environ
    url = environ.get(LOCAL_TEST_DB_ENV)
    if not url:
        raise ApplyRefused(f"{LOCAL_TEST_DB_ENV}가 없습니다 (로컬 테스트 DB에만 적재할 수 있습니다)")
    try:
        target = urlsplit(url)
        hostname = target.hostname
    except ValueError:
        raise ApplyRefused(f"{LOCAL_TEST_DB_ENV} 형식이 올바르지 않습니다") from None
    if target.scheme not in ("postgresql", "postgres"):
        raise ApplyRefused("postgresql:// 주소만 사용할 수 있습니다")
    if hostname not in LOCAL_HOSTS:
        raise ApplyRefused("로컬 DB(127.0.0.1/localhost/::1)에만 적재할 수 있습니다")
    if "test" not in target.path.lstrip("/").lower():
        raise ApplyRefused("DB 이름에 test가 포함된 테스트 DB에만 적재할 수 있습니다")
    params = {key.lower() for key, _ in parse_qsl(target.query, keep_blank_values=True)}
    if params - ALLOWED_URL_PARAMS:
        raise ApplyRefused(f"접속 대상을 바꿀 수 있는 URL 파라미터는 허용하지 않습니다: {sorted(params - ALLOWED_URL_PARAMS)}")
    _refuse_libpq_service(environ)
    local_connection_params(url)          # libpq 해석 기준 검증 (urlsplit 결과만 믿지 않는다)
    return url


def _refuse_libpq_service(environ) -> None:
    blocked = [name for name in BLOCKED_LIBPQ_ENV if environ.get(name)]
    if blocked:
        raise ApplyRefused(f"libpq 서비스 설정({', '.join(blocked)})이 있으면 접속 대상을 확정할 수 없어 적재하지 않습니다")


def local_connection_params(url: str) -> dict[str, str]:
    """libpq 파서로 주소를 해석해 단일 로컬 테스트 DB인지 확인하고, 접속에 쓸 명시적 파라미터를 돌려준다.

    파싱은 접속하지 않으며 환경변수 기본값도 섞지 않는다(PQconninfoParse). 다중 호스트(쉼표, %2C 인코딩 포함)·
    다중 포트·허용하지 않은 파라미터는 거부한다. 돌려주는 값에는 hostaddr(루프백 IP)를 직접 넣어
    접속 때 이름 해석이나 PGHOSTADDR·PGHOST·PGPORT·PGDATABASE 환경변수가 대상을 바꾸지 못하게 한다.
    오류 메시지에는 주소·계정을 넣지 않는다.
    """
    from psycopg2 import ProgrammingError
    from psycopg2.extensions import parse_dsn

    try:
        parsed = parse_dsn(url)
    except ProgrammingError:
        raise ApplyRefused(f"{LOCAL_TEST_DB_ENV}를 libpq가 해석할 수 없습니다") from None
    unknown = sorted(set(parsed) - ALLOWED_DSN_KEYS)
    if unknown:
        raise ApplyRefused(f"허용하지 않은 접속 파라미터: {unknown}")
    host = parsed.get("host")
    if host not in LOOPBACK_HOSTADDR:        # 쉼표가 있는 다중 호스트도 여기서 걸린다
        raise ApplyRefused("단일 로컬 호스트(127.0.0.1/localhost/::1)에만 적재할 수 있습니다")
    port = parsed.get("port", "5432")
    if not re.fullmatch(r"[0-9]{1,5}", port) or not 1 <= int(port) <= 65535:
        raise ApplyRefused("포트는 하나의 숫자여야 합니다")
    dbname = parsed.get("dbname", "")
    if "test" not in dbname.lower():
        raise ApplyRefused("DB 이름에 test가 포함된 테스트 DB에만 적재할 수 있습니다")
    params = {key: parsed[key] for key in ("user", "password", "sslmode") if key in parsed}
    params.update(
        host=host,
        hostaddr=LOOPBACK_HOSTADDR[host],
        port=port,
        dbname=dbname,
        connect_timeout=parsed.get("connect_timeout", "5"),
        application_name=parsed.get("application_name", "playmate_restaurant_import"),
    )
    return params


def connected_peer(connection) -> tuple[str, int] | None:
    """libpq가 실제로 연 TCP 소켓의 상대 주소(IP, 포트). 알 수 없으면 None.

    psycopg2 2.9의 connection.info에는 hostaddr가 없고 info.host는 설정값을 그대로 돌려줄 뿐이라,
    connection.fileno()의 소켓에서 getpeername()으로 실제 연결 주소를 읽는다. 소켓은 detach해 닫지 않는다.
    """
    import socket

    try:
        sock = socket.socket(fileno=connection.fileno())
    except (OSError, ValueError):
        return None
    try:
        peer = sock.getpeername()
    except OSError:
        return None
    finally:
        sock.detach()
    if not isinstance(peer, tuple) or len(peer) < 2:     # 유닉스 소켓 등
        return None
    return peer[0], peer[1]


def verify_connected_target(connection, params: dict[str, str], peer_of=connected_peer) -> None:
    """접속 뒤 실제 연결 주소·포트와 DB 이름을 확인한다. 다르면 ConnectedTargetRefused (호출 측이 연결을 닫는다).

    서버 쪽 inet_server_addr()는 Docker 포트 포워딩(NAT)에서 컨테이너 주소가 나오므로 쓰지 않고,
    클라이언트 소켓의 상대 주소(getpeername)를 본다. Docker의 로컬 포트 포워딩도 클라이언트에서는 루프백이다.
    """
    peer = peer_of(connection)
    if peer is None or peer[0] not in ("127.0.0.1", "::1") or peer[0] != params["hostaddr"]:
        raise ConnectedTargetRefused("실제로 연결된 주소가 검증한 로컬 루프백 주소가 아닙니다")
    if peer[1] != int(params["port"]):
        raise ConnectedTargetRefused("실제로 연결된 포트가 검증한 포트와 다릅니다")
    with connection.cursor() as cursor:
        cursor.execute("SELECT current_database()")
        database = cursor.fetchone()[0]
    connection.rollback()
    if database != params["dbname"] or "test" not in database.lower():
        raise ConnectedTargetRefused("접속한 DB 이름이 검증한 테스트 DB와 다릅니다")


def require_synthetic_rows(rows: list[RestaurantRow]) -> None:
    """외부 데이터 이용 허가 전이므로 가상 데이터 대역 ID만 적재한다. 실제 원본은 여기서 거부된다."""
    real = [row for row in rows if not SYNTHETIC_PLACE_ID_PATTERN.fullmatch(row.kakao_place_id)]
    if real:
        raise ApplyRefused(
            f"가상 데이터 대역이 아닌 장소 ID {len(real)}건 (첫 행 line {real[0].line}). "
            "외부 데이터 이용 허가 전에는 실제 원본을 어떤 DB에도 적재하지 않습니다."
        )


def connect_local_test_db(url: str, driver_connect=None, peer_of=connected_peer):
    """검증한 명시적 파라미터로만 접속하고, 접속 뒤 실제 대상을 확인한다. 실패하면 연결을 닫고 ApplyRefused.

    driver_connect·peer_of는 테스트에서 가짜 드라이버를 넣을 때만 쓴다 (기본 psycopg2.connect·소켓 상대 주소).
    """
    # libpq는 실제 프로세스 환경을 읽으므로 여기서 다시 확인한다 (main의 environ 인자와 무관하게)
    _refuse_libpq_service(os.environ)
    params = local_connection_params(url)
    if driver_connect is None:
        import psycopg2

        driver_connect = psycopg2.connect
    connection = driver_connect(**params)
    try:
        verify_connected_target(connection, params, peer_of)
    except BaseException:
        connection.close()
        raise
    return connection


# ----------------------------------------------------------------------------------------------------------------
# 5. DB 적재 (한 트랜잭션, 커밋은 호출 측)
# ----------------------------------------------------------------------------------------------------------------
@dataclass
class ApplyPlan:
    inserts: list[RestaurantRow] = field(default_factory=list)
    updates: list[RestaurantRow] = field(default_factory=list)      # 더 최신 + 내용 다름
    refreshes: list[RestaurantRow] = field(default_factory=list)    # 더 최신 + 내용 같음 (수집 시각만 갱신)
    unchanged: int = 0                                              # 같은 시각 + 모두 같음
    stale: int = 0                                                  # 더 오래됨
    conflicts: list[RestaurantRow] = field(default_factory=list)    # 같은 시각 + 다름
    closure_hides: int = 0                                          # update·refresh 중 CLOSED + 기존 VISIBLE


def classify(rows: list[RestaurantRow], existing: dict[str, tuple],
             visibilities: dict[str, str] | None = None) -> ApplyPlan:
    """기존 행(MANAGED_COLUMNS 순서의 튜플)과 source_collected_at·내용을 비교해 나눈다.

    입력 < 기존: stale / 입력 = 기존: 모두 같으면 unchanged, 다르면 conflict(전체 중단)
    입력 > 기존: 내용(CONTENT_COLUMNS)이 다르면 update, 같으면 refresh.
    refresh로 기존 수집 시각을 최신으로 올려 두어야, 뒤늦게 들어온 중간 시점 데이터가 stale로 걸러진다.
    폐업 숨김: 최신성 검사를 통과한 update·refresh 중 입력이 CLOSED이고 기존 VISIBLE이면 HIDDEN으로 바뀐다 (closure_hides).
    """
    visibilities = visibilities or {}
    plan = ApplyPlan()
    content_size = len(CONTENT_COLUMNS)
    collected_index = MANAGED_COLUMNS.index("source_collected_at")
    for row in rows:
        current = existing.get(row.kakao_place_id)
        if current is None:
            plan.inserts.append(row)
            continue
        incoming = row.managed_values()
        current_collected = current[collected_index]
        if row.source_collected_at < current_collected:
            plan.stale += 1
        elif row.source_collected_at == current_collected:
            if incoming == tuple(current):
                plan.unchanged += 1
            else:
                plan.conflicts.append(row)
        else:
            if incoming[:content_size] == tuple(current[:content_size]):
                plan.refreshes.append(row)
            else:
                plan.updates.append(row)
            if row.business_status == "CLOSED" and visibilities.get(row.kakao_place_id) == "VISIBLE":
                plan.closure_hides += 1
    return plan


def _acquire_lock(cursor) -> None:
    cursor.execute("SELECT pg_try_advisory_xact_lock(%s)", (IMPORT_LOCK_KEY,))
    if not cursor.fetchone()[0]:
        raise ImportAborted("다른 맛집 적재가 실행 중입니다 (advisory lock). 끝난 뒤 다시 실행하세요.")


def _check_schema(cursor) -> None:
    cursor.execute("SELECT to_regclass('public.restaurants'), "
                   "(SELECT COUNT(*) FROM public.restaurant_categories WHERE category_code = ANY(%s))",
                   (list(CATEGORY_CODES.values()),))
    table, categories = cursor.fetchone()
    if table is None or categories != len(CATEGORY_CODES):
        raise ImportAborted("071_restaurants.sql이 적용되지 않았거나 음식 종류 8종이 없습니다")


def _fetch_existing(cursor, place_ids: list[str]) -> tuple[dict[str, tuple], dict[str, str]]:
    """기존 행의 관리 컬럼 값과 visibility를 잠그고 읽는다."""
    existing: dict[str, tuple] = {}
    visibilities: dict[str, str] = {}
    for start in range(0, len(place_ids), BATCH_SIZE):
        chunk = place_ids[start:start + BATCH_SIZE]
        cursor.execute(
            f"SELECT kakao_place_id, visibility, {', '.join(MANAGED_COLUMNS)} FROM public.restaurants "
            "WHERE kakao_place_id = ANY(%s) FOR UPDATE",
            (chunk,),
        )
        for record in cursor.fetchall():
            visibilities[record[0]] = record[1]
            existing[record[0]] = tuple(record[2:])
    return existing, visibilities


_INSERT_COLUMNS = ("kakao_place_id", *MANAGED_COLUMNS, "visibility")
_UPSERT_SQL = f"""
    INSERT INTO public.restaurants ({', '.join(_INSERT_COLUMNS)})
    VALUES %s
    ON CONFLICT (kakao_place_id) DO UPDATE
    SET {', '.join(f'{column} = EXCLUDED.{column}' for column in MANAGED_COLUMNS)},
        -- 운영자 공개 설정은 보존하되, 최신 데이터에서 폐업이 확정되면(CLOSED) 숨긴다. 자동으로 VISIBLE로 바꾸는 경로는 없다.
        visibility = CASE WHEN EXCLUDED.business_status = 'CLOSED' THEN 'HIDDEN' ELSE restaurants.visibility END,
        updated_at = CURRENT_TIMESTAMP
    WHERE restaurants.source_collected_at < EXCLUDED.source_collected_at
      AND ({', '.join(f'restaurants.{column}' for column in CONTENT_COLUMNS)})
          IS DISTINCT FROM ({', '.join(f'EXCLUDED.{column}' for column in CONTENT_COLUMNS)})
    RETURNING (xmax = 0) AS inserted
"""
# 재검증: 더 최신 + 내용이 같은 행은 수집·검증 시각만 올린다. updated_at(실질 정보 변경 시각)은 그대로 둔다.
# 예외: 폐업(CLOSED)인데 VISIBLE로 남아 있던 행(운영자 수동 변경 등)은 재검증에서도 HIDDEN으로 바꾸고, 그때만 updated_at을 갱신한다.
_REFRESH_SQL = f"""
    UPDATE public.restaurants AS r
    SET {', '.join(f'{column} = v.{column}' for column in SOURCE_META_COLUMNS)},
        visibility = CASE WHEN v.business_status = 'CLOSED' THEN 'HIDDEN' ELSE r.visibility END,
        updated_at = CASE WHEN v.business_status = 'CLOSED' AND r.visibility = 'VISIBLE'
                          THEN CURRENT_TIMESTAMP ELSE r.updated_at END
    FROM (VALUES %s) AS v(kakao_place_id, {', '.join(MANAGED_COLUMNS)})
    WHERE r.kakao_place_id = v.kakao_place_id
      AND r.source_collected_at < v.source_collected_at
      AND ({', '.join(f'r.{column}' for column in CONTENT_COLUMNS)})
          IS NOT DISTINCT FROM ({', '.join(f'v.{column}' for column in CONTENT_COLUMNS)})
    RETURNING r.kakao_place_id
"""
_REFRESH_TEMPLATE = "(%s, " + ", ".join(f"%s::{sql_type}" for sql_type in _MANAGED_SQL_TYPES) + ")"


def import_rows(cursor, rows: list[RestaurantRow], batch_size: int = BATCH_SIZE) -> ApplyReport:
    """잠금 → 스키마 확인 → 기존 행 비교 → 충돌이 있으면 중단 → 신규·갱신만 UPSERT. 어떤 행도 지우지 않는다."""
    from psycopg2.extras import execute_values

    _acquire_lock(cursor)
    _check_schema(cursor)
    existing, visibilities = _fetch_existing(cursor, [row.kakao_place_id for row in rows])
    plan = classify(rows, existing, visibilities)
    if plan.conflicts:
        first = plan.conflicts[0]
        raise ImportAborted(
            f"수집 시각이 같은데 내용이 다른 음식점 {len(plan.conflicts)}건 (첫 행 line {first.line}, "
            f"장소 ID {first.kakao_place_id}). 같은 시점 데이터 중 어느 쪽이 맞는지 확인 전에는 적재하지 않습니다."
        )

    report = ApplyReport(unchanged=plan.unchanged, skipped_stale=plan.stale, hidden_by_closure=plan.closure_hides)
    writes = plan.inserts + plan.updates
    for start in range(0, len(writes), batch_size):
        chunk = writes[start:start + batch_size]
        values = [(row.kakao_place_id, *row.managed_values(), row.initial_visibility) for row in chunk]
        returned = execute_values(cursor, _UPSERT_SQL, values, page_size=len(values), fetch=True)
        report.inserted += sum(1 for (inserted,) in returned if inserted)
        report.updated += sum(1 for (inserted,) in returned if not inserted)
    for start in range(0, len(plan.refreshes), batch_size):
        chunk = plan.refreshes[start:start + batch_size]
        values = [(row.kakao_place_id, *row.managed_values()) for row in chunk]
        returned = execute_values(cursor, _REFRESH_SQL, values, template=_REFRESH_TEMPLATE,
                                  page_size=len(values), fetch=True)
        report.refreshed += len(returned)
    # 잠금 아래에서 계획한 건수와 실제 반영 건수가 다르면 통계를 믿을 수 없으므로 롤백한다.
    planned = (len(plan.inserts), len(plan.updates), len(plan.refreshes))
    actual = (report.inserted, report.updated, report.refreshed)
    if actual != planned:
        raise ImportAborted(f"계획(신규/갱신/재검증 {planned})과 실제 반영({actual}) 건수가 다릅니다")
    # 이번에 쓴 행 중 CLOSED인데 VISIBLE로 남은 행이 있으면 폐업 숨김 정책이 우회된 것이므로 롤백한다.
    written = [row.kakao_place_id for row in plan.inserts + plan.updates + plan.refreshes]
    if written:
        cursor.execute("SELECT COUNT(*) FROM public.restaurants WHERE kakao_place_id = ANY(%s) "
                       "AND business_status = 'CLOSED' AND visibility = 'VISIBLE'", (written,))
        if cursor.fetchone()[0]:
            raise ImportAborted("폐업(CLOSED)인데 VISIBLE로 남은 행이 있어 롤백합니다")
    return report


def apply_to_local_test_db(rows: list[RestaurantRow], environ=None, connect=connect_local_test_db) -> ApplyReport:
    """안전장치를 모두 통과한 뒤에만 접속하고, 한 트랜잭션으로 적재한다. 실패하면 전체 롤백."""
    url = require_local_test_db_url(environ)
    require_synthetic_rows(rows)
    connection = connect(url)
    try:
        with connection.cursor() as cursor:
            report = import_rows(cursor, rows)
        connection.commit()
        report.committed = True
        return report
    except BaseException:
        connection.rollback()
        raise
    finally:
        connection.close()


# ----------------------------------------------------------------------------------------------------------------
# 6. 출력 · CLI
# ----------------------------------------------------------------------------------------------------------------
def print_validation(result: ValidationResult, show_errors: int) -> None:
    candidates = [row for row in result.rows if row.initial_visibility == "VISIBLE"]
    print(f"입력 행 {result.total_rows}건: 검증 성공 {result.valid_rows}건, 실패 {result.invalid_lines}건 "
          f"(오류 {len(result.errors)}개), 중복 장소 ID {result.duplicate_place_ids}개")
    category_names = {code: name for name, code in CATEGORY_CODES.items()}
    category_counts = Counter(row.category_code for row in result.rows)
    print("카테고리: " + ", ".join(f"{category_names[c]}({c}) {category_counts[c]}" for c in CATEGORY_CODES.values()))
    statuses = Counter(row.business_status for row in result.rows)
    print("영업 상태: " + ", ".join(f"{s} {statuses[s]}" for s in ("LICENSE_ACTIVE", "CLOSED", "UNVERIFIED")))
    results = Counter(row.verification_result for row in result.rows)
    low_closed = sum(1 for row in result.rows if row.verification_result == "LOW_CONFIDENCE" and row.closed_date)
    print("검증 결과: " + ", ".join(f"{r} {results[r]}" for r in ("MATCHED", "LOW_CONFIDENCE", "NOT_FOUND"))
          + f" (LOW_CONFIDENCE 폐업일 후보 {low_closed}건은 UNVERIFIED로 유지)")
    candidate_counts = Counter(row.category_code for row in candidates)
    print(f"초기 공개 후보(신규 INSERT 시 VISIBLE: {PUBLIC_DISTANCE_LIMIT_M}m 이내 + LICENSE_ACTIVE) {len(candidates)}건: "
          + ", ".join(f"{category_names[c]} {n}" for c, n in candidate_counts.most_common()))
    print("선택 값 누락(NULL 저장): " + ", ".join(f"{name} {result.missing_optional[name]}"
                                          for name in ("road_address", "verified_at")))
    print(f"저장하지 않는 컬럼 {len(result.excluded_columns)}개: {', '.join(result.excluded_columns)}")
    if result.errors:
        codes = Counter((error.field, error.code) for error in result.errors)
        print("오류 유형: " + ", ".join(f"{f}:{c} {n}" for (f, c), n in sorted(codes.items())))
        for error in result.errors[:show_errors]:
            print(f"  line {error.line} | 장소 ID {error.place_id} | {error.field} | {error.code}")
        if len(result.errors) > show_errors:
            print(f"  ... 외 {len(result.errors) - show_errors}개")


def main(argv=None, environ=None, connect=connect_local_test_db) -> int:
    parser = argparse.ArgumentParser(
        description="구 카카오 스키마 전용 도구. 공공데이터는 prepare_restaurants.py로 검사하세요.",
    )
    parser.add_argument("--input", required=True, type=Path, help="restaurant_data.zip 또는 restaurants.csv")
    parser.add_argument("--apply", action="store_true",
                        help=f"{LOCAL_TEST_DB_ENV}의 로컬 테스트 DB에 가상 데이터만 저장 (기본은 dry-run, DB 접속 없음)")
    parser.add_argument("--show-errors", type=int, default=20, help="자세히 보여 줄 오류 수 (기본 20)")
    args = parser.parse_args(argv)

    try:
        result = load_and_validate(args.input)
    except InputFormatError as error:
        print(f"입력 오류: {error}")
        return 1
    print_validation(result, args.show_errors)

    if not args.apply:
        print("dry-run: DB 접속 없음, DB 쓰기 없음. 저장은 --apply (로컬 테스트 DB + 가상 데이터만).")
        return 1 if result.errors else 0
    if result.errors:
        print("적재 중단: 입력 검증 오류가 있어 DB에 접속하지 않았습니다 (DB 쓰기 없음).")
        return 1
    try:
        report = apply_to_local_test_db(result.rows, environ=environ, connect=connect)
    except ConnectedTargetRefused as error:
        print(f"적재 거부: {error} (접속 후 확인 실패 → 연결 닫음, DB 쓰기 없음)")
        return 1
    except ApplyRefused as error:
        print(f"적재 거부: {error} (DB 접속 없음, DB 쓰기 없음)")
        return 1
    except ImportAborted as error:
        print(f"적재 실패: {error} → 트랜잭션 전체 롤백 (반영 0건)")
        return 1
    except Exception as error:   # noqa: BLE001 - DB 오류 메시지에는 접속 정보가 없으므로 유형과 함께 보여 준다
        print(f"적재 실패: {type(error).__name__} → 트랜잭션 전체 롤백 (반영 0건)")
        return 1
    print(f"적재 완료(커밋): 신규 INSERT {report.inserted}건, 변경 UPDATE {report.updated}건, "
          f"수집 시각 갱신(refreshed) {report.refreshed}건, 변경 없음 {report.unchanged}건, "
          f"오래된 데이터 건너뜀 {report.skipped_stale}건, "
          f"폐업으로 숨김 처리 {report.hidden_by_closure}건(UPDATE·refreshed 중)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
