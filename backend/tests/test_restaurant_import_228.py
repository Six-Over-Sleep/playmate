"""맛집 원본 적재 스크립트(database/scripts/import_restaurants.py)를 DB 없이 확인한다 (Issue #228).

가상 음식점 데이터만 쓴다. 파싱·검증·상태 매핑·공개 후보·허용 목록·dry-run 무접속·--apply 안전장치를 본다.
실제 PostgreSQL UPSERT는 tests/integration/test_postgres_restaurant_import_228.py에서 일회용 DB로 확인한다.
실제 원본 ZIP dry-run은 PLAYMATE_RESTAURANT_SOURCE_ZIP이 있을 때만 읽기 전용으로 실행한다.
"""
import csv
import importlib.util
import io
import os
import sys
import zipfile
from datetime import date, datetime
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]

def load_importer():
    """스크립트를 모듈로 불러온다. dataclass가 모듈을 찾을 수 있도록 sys.modules에 등록한다 (통합 테스트와 공유)."""
    if "import_restaurants" in sys.modules:
        return sys.modules["import_restaurants"]
    spec = importlib.util.spec_from_file_location(
        "import_restaurants", ROOT / "database" / "scripts" / "import_restaurants.py"
    )
    module = importlib.util.module_from_spec(spec)
    sys.modules["import_restaurants"] = module
    spec.loader.exec_module(module)
    return module


importer = load_importer()

# 실제 원본 restaurants.csv와 같은 헤더 (값은 모두 가상)
HEADER = [
    "restaurant_id", "category_name", "restaurant_name", "road_address", "latitude", "longitude",
    "distance_meter", "walking_minutes", "phone", "price_range", "recommended_menu", "business_hours",
    "source_name", "source_url", "kakao_rating", "kakao_review_count", "source_collected_at", "verified_at",
    "restaurant_status", "license_no", "verification_source", "verification_note", "external_place_id",
]
SAFE_LOCAL_URL = "postgresql://u:p@127.0.0.1:55432/playmate_test"


def synthetic(n: int = 1, **over) -> dict:
    """가상 데이터 대역(999999…) ID를 쓰는 정상 행. MATCHED + 폐업일 없음 + 280m → LICENSE_ACTIVE·공개 후보."""
    row = {
        "restaurant_id": str(n), "category_name": "한식", "restaurant_name": f"가상식당{n}",
        "road_address": "가상시 가상로 1", "latitude": "37.48", "longitude": "126.88",
        "distance_meter": "280", "walking_minutes": "5", "phone": "000-0000-0000",
        "price_range": "8,000원", "recommended_menu": "가상메뉴", "business_hours": "월 10:00 ~ 20:00",
        "source_name": "KAKAO", "source_url": "http://example.invalid/1", "kakao_rating": "4.0",
        "kakao_review_count": "3", "source_collected_at": "2026-10-05 00:40:00", "verified_at": "2026-10-05 00:40:00",
        "restaurant_status": "HIDDEN", "license_no": "0000", "verification_source": "FOOD_SAFETY_KOREA",
        "verification_note": "MATCHED / score=100.0 / distance=2.0m / closed=",
        "external_place_id": f"9999990000{n:06d}",
    }
    row.update(over)
    return row


def to_csv(rows, header=HEADER, bom=True) -> str:
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer, lineterminator="\r\n")
    writer.writerow(header)
    for row in rows:
        writer.writerow([row.get(name, "") for name in header] if isinstance(row, dict) else row)
    return ("﻿" if bom else "") + buffer.getvalue()


def validate(rows, **kw):
    return importer.validate_csv_text(to_csv(rows, **kw))


def errors_of(result):
    return {(e.field, e.code) for e in result.errors}


# ---------------------------------------------------------------- 입력 형식 ----------------------------------------
def test_valid_csv_and_zip_inputs(tmp_path):
    text = to_csv([synthetic(1), synthetic(2, category_name="카페")])
    csv_path = tmp_path / "restaurants.csv"
    csv_path.write_bytes(text.encode("utf-8"))
    zip_path = tmp_path / "restaurant_data.zip"
    with zipfile.ZipFile(zip_path, "w") as archive:
        archive.writestr("restaurants.csv", text.encode("utf-8"))
        archive.writestr("restaurant_reviews.csv", "외부 후기는 읽지 않는다")
    for path in (csv_path, zip_path):
        result = importer.load_and_validate(path)
        assert (result.total_rows, result.valid_rows, result.errors) == (2, 2, [])
        assert [r.category_code for r in result.rows] == ["KOREAN", "CAFE"]


def test_zip_without_single_restaurants_csv_is_rejected(tmp_path):
    zip_path = tmp_path / "x.zip"
    with zipfile.ZipFile(zip_path, "w") as archive:
        archive.writestr("other.csv", "a")
    with pytest.raises(importer.InputFormatError, match="정확히 1개"):
        importer.load_and_validate(zip_path)


def test_wrong_encoding_and_extension(tmp_path):
    path = tmp_path / "restaurants.csv"
    path.write_bytes(to_csv([synthetic()]).encode("cp949", errors="ignore").replace(b"\xef\xbb\xbf", b""))
    with pytest.raises(importer.InputFormatError, match="UTF-8"):
        importer.load_and_validate(path)
    other = tmp_path / "restaurants.txt"
    other.write_text("x", encoding="utf-8")
    with pytest.raises(importer.InputFormatError, match=r"\.zip 또는 \.csv"):
        importer.load_and_validate(other)
    with pytest.raises(importer.InputFormatError, match="비어"):
        importer.validate_csv_text("")


def test_missing_and_duplicate_headers():
    with pytest.raises(importer.InputFormatError, match="필수 헤더 누락.*external_place_id"):
        validate([synthetic()], header=[h for h in HEADER if h != "external_place_id"])
    with pytest.raises(importer.InputFormatError, match="중복 헤더"):
        validate([], header=HEADER + ["latitude"])


def test_column_count_mismatch_is_row_error():
    result = validate([["1", "한식"]])
    assert errors_of(result) == {("*", "column_count")} and result.valid_rows == 0


# ---------------------------------------------------------------- 값 검증 -------------------------------------------
@pytest.mark.parametrize("over, expected", [
    (dict(external_place_id=""), ("external_place_id", "required")),
    (dict(external_place_id="12a"), ("external_place_id", "invalid_format")),
    (dict(external_place_id="1" * 21), ("external_place_id", "invalid_format")),
    (dict(external_place_id=" 123"), ("external_place_id", "invalid_format")),
    (dict(restaurant_name="   "), ("restaurant_name", "required")),
    (dict(restaurant_name="가" * 101), ("restaurant_name", "too_long")),
    (dict(road_address="가" * 201), ("road_address", "too_long")),
    (dict(category_name="디저트"), ("category_name", "unknown_category")),
    (dict(category_name=""), ("category_name", "required")),
    (dict(latitude="91"), ("latitude", "out_of_range")),
    (dict(longitude="-180.5"), ("longitude", "out_of_range")),
    (dict(latitude="NaN"), ("latitude", "not_finite")),
    (dict(longitude="Infinity"), ("longitude", "not_finite")),
    (dict(latitude="abc"), ("latitude", "not_number")),
    (dict(latitude=""), ("latitude", "required")),
    (dict(distance_meter="-1"), ("distance_meter", "negative")),
    (dict(distance_meter="12.5"), ("distance_meter", "not_integer")),
    (dict(walking_minutes="5.0"), ("walking_minutes", "not_integer")),
    (dict(walking_minutes="0", distance_meter="0"), ("walking_minutes", "out_of_range")),
    (dict(walking_minutes="40000"), ("walking_minutes", "out_of_range")),
    (dict(walking_minutes="6"), ("walking_minutes", "walk_minutes_mismatch")),
    (dict(source_collected_at=""), ("source_collected_at", "required")),
    (dict(source_collected_at="2026-13-05 00:00:00"), ("source_collected_at", "invalid_datetime")),
    (dict(verified_at="2026/10/05"), ("verified_at", "invalid_datetime")),
    (dict(verification_note="MATCHED"), ("verification_note", "invalid_format")),
    (dict(verification_note="MATCHED / score=100.0 / distance=2.0m / closed=20261399"),
     ("verification_note", "invalid_closed_date")),
    (dict(verification_note="MATCHED / score=None / distance=Nonem / closed="), ("verification_note", "inconsistent_note")),
    (dict(verification_note="NOT_FOUND / score=None / distance=Nonem / closed=20250101"),
     ("verification_note", "inconsistent_note")),
    (dict(restaurant_status="OPEN"), ("restaurant_status", "unknown_status")),
    (dict(source_name="NAVER"), ("source_name", "unexpected_source")),
])
def test_invalid_values_are_reported_not_fixed(over, expected):
    result = validate([synthetic(1), synthetic(2, **over)])
    assert expected in errors_of(result)
    assert result.valid_rows == 1 and result.invalid_lines == 1      # 잘못된 행을 보정하거나 조용히 버리지 않는다
    error = result.errors[0]
    assert error.line == 3                                           # 헤더 1행 + 두 번째 데이터 행
    assert error.place_id in ("-", synthetic(2)["external_place_id"])


def test_error_report_hides_invalid_raw_id():
    result = validate([synthetic(1, external_place_id="abc")])
    assert result.errors[0].place_id == "-"


def test_duplicate_place_id_in_file():
    result = validate([synthetic(1), synthetic(2, external_place_id=synthetic(1)["external_place_id"]), synthetic(3)])
    assert result.duplicate_place_ids == 1
    assert errors_of(result) == {("external_place_id", "duplicate_in_file")}
    assert result.valid_rows == 2


def test_walk_minutes_formula_boundaries():
    assert [importer.expected_walk_minutes(d) for d in (0, 1, 67, 68, 1000, 3000)] == [1, 1, 1, 2, 15, 45]


def test_blank_optional_values_become_null():
    result = validate([synthetic(1, road_address="  ", verified_at=" ")])
    row = result.rows[0]
    assert (row.road_address, row.verified_at) == (None, None)
    assert result.missing_optional == {"road_address": 1, "verified_at": 1}


def test_parsed_types():
    row = validate([synthetic(1, restaurant_name="  가상 국밥  ")]).rows[0]
    assert row.name == "가상 국밥"
    assert (row.latitude, row.distance_m, row.walk_minutes) == (37.48, 280, 5)
    assert row.source_collected_at == datetime(2026, 10, 5, 0, 40)


# ---------------------------------------------------------------- 상태 매핑 -------------------------------------------
@pytest.mark.parametrize("note, source_status, business, result_code, closed", [
    ("MATCHED / score=100.0 / distance=2.0m / closed=", "HIDDEN", "LICENSE_ACTIVE", "MATCHED", None),
    ("MATCHED / score=95.0 / distance=34.2m / closed=20250630", "CLOSED", "CLOSED", "MATCHED", date(2025, 6, 30)),
    ("LOW_CONFIDENCE / score=63.0 / distance=Nonem / closed=", "HIDDEN", "UNVERIFIED", "LOW_CONFIDENCE", None),
    # LOW_CONFIDENCE의 폐업일은 폐업 확정 근거가 아니다: UNVERIFIED, closed_date는 참고용 보존
    ("LOW_CONFIDENCE / score=63.0 / distance=Nonem / closed=20240101", "HIDDEN", "UNVERIFIED", "LOW_CONFIDENCE",
     date(2024, 1, 1)),
    ("NOT_FOUND / score=None / distance=Nonem / closed=None", "HIDDEN", "UNVERIFIED", "NOT_FOUND", None),
])
def test_status_mapping(note, source_status, business, result_code, closed):
    row = validate([synthetic(1, verification_note=note, restaurant_status=source_status)]).rows[0]
    assert (row.business_status, row.verification_result, row.closed_date) == (business, result_code, closed)


@pytest.mark.parametrize("note, source_status", [
    ("MATCHED / score=100.0 / distance=2.0m / closed=", "CLOSED"),                 # 원본 CLOSED인데 폐업 근거 없음
    ("LOW_CONFIDENCE / score=63.0 / distance=Nonem / closed=20240101", "CLOSED"),  # 낮은 신뢰도로는 폐업 확정 불가
    ("NOT_FOUND / score=None / distance=Nonem / closed=None", "CLOSED"),
    ("MATCHED / score=95.0 / distance=34.2m / closed=20250630", "HIDDEN"),         # 폐업 확정인데 원본은 CLOSED 아님
])
def test_contradictory_status_is_error_not_promoted(note, source_status):
    result = validate([synthetic(1, verification_note=note, restaurant_status=source_status)])
    assert errors_of(result) == {("restaurant_status", "status_conflict")}
    assert result.rows == []


@pytest.mark.parametrize("distance, walk, note, visibility", [
    ("1000", "15", "MATCHED / score=100.0 / distance=2.0m / closed=", "VISIBLE"),   # 1km 경계 포함
    ("1001", "15", "MATCHED / score=100.0 / distance=2.0m / closed=", "HIDDEN"),
    ("10", "1", "LOW_CONFIDENCE / score=63.0 / distance=Nonem / closed=", "HIDDEN"),
])
def test_initial_visibility_boundary(distance, walk, note, visibility):
    row = validate([synthetic(1, distance_meter=distance, walking_minutes=walk, verification_note=note)]).rows[0]
    assert row.initial_visibility == visibility


def test_closed_is_hidden_even_nearby():
    row = validate([synthetic(1, restaurant_status="CLOSED",
                              verification_note="MATCHED / score=95.0 / distance=3.0m / closed=20250630")]).rows[0]
    assert (row.business_status, row.initial_visibility) == ("CLOSED", "HIDDEN")


# ---------------------------------------------------------------- 허용 목록 -------------------------------------------
def test_only_allowlisted_columns_are_kept():
    result = validate([synthetic(1)])
    assert set(result.excluded_columns) == {
        "restaurant_id", "phone", "price_range", "recommended_menu", "business_hours", "source_url",
        "kakao_rating", "kakao_review_count", "license_no", "verification_source",
    }
    row = result.rows[0]
    values = {name: getattr(row, name) for name in importer.MANAGED_COLUMNS}
    assert "8,000원" not in values.values() and "가상메뉴" not in values.values()
    # 상세 정보(가격대·추천 메뉴·영업시간)·외부 평점·전화번호는 INSERT/UPDATE SQL에도 없다
    for column in ("price_range", "recommended_menu", "business_hours", "kakao_rating", "phone", "license_no", "raw_json"):
        assert column not in importer._UPSERT_SQL
    assert "visibility = EXCLUDED" not in importer._UPSERT_SQL and "created_at" not in importer._UPSERT_SQL


# ---------------------------------------------------------------- 최신 수집 시각 보호 정책 ---------------------------
def _row(collected, **over):
    return validate([synthetic(1, source_collected_at=collected, **over)]).rows[0]


@pytest.mark.parametrize("incoming, expected", [
    (dict(collected="2026-10-01 00:00:00"), "stale"),                                         # 입력 < 기존
    (dict(collected="2026-10-01 00:00:00", restaurant_name="옛 이름"), "stale"),
    (dict(collected="2026-10-05 00:40:00"), "unchanged"),                                     # 같은 시각, 같음
    (dict(collected="2026-10-05 00:40:00", restaurant_name="다른 이름"), "conflict"),         # 같은 시각, 다름
    (dict(collected="2026-10-05 00:40:00", verified_at="2026-10-05 00:41:00"), "conflict"),
    (dict(collected="2026-11-01 00:00:00"), "refresh"),                                       # 입력 > 기존, 내용 같음
    (dict(collected="2026-11-01 00:00:00", verified_at="2026-11-01 00:00:00"), "refresh"),    # 재검증 시각은 메타데이터
    (dict(collected="2026-11-01 00:00:00", restaurant_name="새 이름"), "update"),             # 입력 > 기존, 다름
])
def test_classify_policy(incoming, expected):
    current = _row("2026-10-05 00:40:00")
    collected = incoming.pop("collected")
    plan = importer.classify([_row(collected, **incoming)], {current.kakao_place_id: current.managed_values()})
    counts = {"stale": plan.stale, "unchanged": plan.unchanged, "conflict": len(plan.conflicts),
              "refresh": len(plan.refreshes), "update": len(plan.updates), "insert": len(plan.inserts)}
    assert {k for k, v in counts.items() if v} == {expected}


def test_sql_guards_match_python_policy():
    upsert, refresh = (" ".join(sql.split()) for sql in (importer._UPSERT_SQL, importer._REFRESH_SQL))
    assert "verified_at" not in importer.CONTENT_COLUMNS and "source_collected_at" not in importer.CONTENT_COLUMNS
    # UPDATE: 더 최신 + 내용 다름일 때만, updated_at 갱신
    assert "WHERE restaurants.source_collected_at < EXCLUDED.source_collected_at" in upsert
    assert f"IS DISTINCT FROM ({', '.join('EXCLUDED.' + c for c in importer.CONTENT_COLUMNS)})" in upsert
    assert "updated_at = CURRENT_TIMESTAMP" in upsert
    # refreshed: 더 최신 + 내용 같음일 때만, 수집·검증 시각만 (폐업 숨김 예외 외에는 updated_at·visibility 불변)
    assert "SET verified_at = v.verified_at, source_collected_at = v.source_collected_at," in refresh
    assert "r.source_collected_at < v.source_collected_at" in refresh
    assert f"IS NOT DISTINCT FROM ({', '.join('v.' + c for c in importer.CONTENT_COLUMNS)})" in refresh
    for column in ("created_at", "price_range", "recommended_menu", "business_hours"):
        assert column not in refresh
    # 폐업 숨김: 두 경로 모두 CLOSED일 때만 HIDDEN, 그 외에는 기존 값. 자동으로 VISIBLE로 바꾸는 SQL은 없다.
    assert "visibility = CASE WHEN EXCLUDED.business_status = 'CLOSED' THEN 'HIDDEN' ELSE restaurants.visibility END" in upsert
    assert "visibility = CASE WHEN v.business_status = 'CLOSED' THEN 'HIDDEN' ELSE r.visibility END" in refresh
    assert ("updated_at = CASE WHEN v.business_status = 'CLOSED' AND r.visibility = 'VISIBLE' "
            "THEN CURRENT_TIMESTAMP ELSE r.updated_at END") in refresh
    for sql in (upsert, refresh):
        assert "THEN 'VISIBLE'" not in sql and "ELSE 'VISIBLE'" not in sql
        assert ", visibility = 'VISIBLE'" not in sql and "SET visibility = 'VISIBLE'" not in sql
    assert importer._REFRESH_TEMPLATE.count("%s") == 1 + len(importer.MANAGED_COLUMNS)


def test_extra_unknown_external_column_is_ignored():
    header = HEADER + ["raw_json"]
    result = validate([dict(synthetic(1), raw_json='{"secret": 1}')], header=header)
    assert result.valid_rows == 1 and "raw_json" in result.excluded_columns


# ---------------------------------------------------------------- dry-run / --apply 안전장치 ------------------------
def _write(tmp_path, rows) -> Path:
    path = tmp_path / "restaurants.csv"
    path.write_text(to_csv(rows), encoding="utf-8")
    return path


def _forbidden_connect(url):
    raise AssertionError("DB에 접속하면 안 된다")


def test_dry_run_never_connects_or_imports_db_driver(tmp_path, capsys, monkeypatch):
    monkeypatch.delitem(sys.modules, "psycopg2", raising=False)
    monkeypatch.setitem(sys.modules, "psycopg2", None)       # import 시도 자체가 실패하도록
    code = importer.main(["--input", str(_write(tmp_path, [synthetic(1)]))],
                         environ={"PLAYMATE_LOCAL_TEST_DB_URL": SAFE_LOCAL_URL}, connect=_forbidden_connect)
    assert code == 0
    out = capsys.readouterr().out
    assert "DB 접속 없음, DB 쓰기 없음" in out and "초기 공개 후보" in out


def test_dry_run_with_errors_exits_nonzero(tmp_path, capsys):
    code = importer.main(["--input", str(_write(tmp_path, [synthetic(1, latitude="NaN")]))],
                         connect=_forbidden_connect)
    out = capsys.readouterr().out
    assert code == 1 and "latitude | not_finite" in out


@pytest.mark.parametrize("rows", [[1], [1, 2]])
def test_legacy_apply_is_disabled_before_reading_input_or_connecting(tmp_path, capsys, monkeypatch, rows):
    # 구 카카오 적재는 현재 071(공공데이터 스키마)과 맞지 않으므로 입력을 읽거나 DB에 접속하기 전에 거부한다.
    # DB에서 SQL 오류로 롤백되는 것에 기대지 않는다.
    monkeypatch.setattr(importer, "load_and_validate", lambda path: pytest.fail("입력을 읽으면 안 된다"))
    monkeypatch.setattr(importer, "import_rows", lambda *args, **kwargs: pytest.fail("적재하면 안 된다"))
    path = _write(tmp_path, [synthetic(n) for n in rows]) if len(rows) == 1 else tmp_path / "missing.csv"
    code = importer.main(["--input", str(path), "--apply"],
                         environ={"PLAYMATE_LOCAL_TEST_DB_URL": SAFE_LOCAL_URL}, connect=_forbidden_connect)
    out = capsys.readouterr().out
    assert code == 2 and "적재 거부" in out and "비활성화" in out and "DB 접속 없음" in out
    with pytest.raises(importer.ApplyRefused, match="비활성화"):
        importer.apply_to_local_test_db([], environ={"PLAYMATE_LOCAL_TEST_DB_URL": SAFE_LOCAL_URL},
                                        connect=_forbidden_connect)


def test_real_looking_place_ids_are_refused_by_synthetic_guard(tmp_path):
    # 실제 카카오 형식(10자리) ID는 가상 데이터 대역이 아니므로 거부한다 (안전장치 함수 자체는 유지)
    result = importer.load_and_validate(_write(tmp_path, [synthetic(1), synthetic(2, external_place_id="2053195134")]))
    with pytest.raises(importer.ApplyRefused, match="이용 허가"):
        importer.require_synthetic_rows(result.rows)


@pytest.mark.parametrize("url", [
    None,
    "postgresql://u:p@db.example.com:5432/playmate_test",          # 원격
    "postgresql://u:p@10.0.0.5:5432/playmate_test",                  # 사설망(EC2 등)
    "postgresql://u:p@127.0.0.1:5432/playmate",                     # 이름에 test 없음 (운영 이름)
    "postgresql://u:p@127.0.0.1:5432/playmate_test?host=db.example.com",   # 쿼리로 host 덮어쓰기
    "postgresql://u:p@127.0.0.1:5432/playmate_test?service=prod",
    "postgresql:///playmate_test",                                   # host 없음 → PGHOST/소켓에 의존
    "mysql://u:p@127.0.0.1/playmate_test",
    # 다중 호스트: libpq는 첫 호스트 접속에 실패하면 다음 호스트로 넘어간다 (urlsplit은 첫 호스트만 본다)
    "postgresql://u:p@127.0.0.1:1,db.example.com:5432/playmate_test",
    "postgresql://u:p@127.0.0.1:55432,10.0.0.5:5432/playmate_test",
    "postgresql://u:p@127.0.0.1,127.0.0.1/playmate_test",                 # 모두 루프백이어도 다중 호스트는 거부
    "postgresql://u:p@127.0.0.1%2Cdb.example.com:5432/playmate_test",    # 쉼표를 %2C로 인코딩
    "postgresql://u:p@%31%32%37.0.0.1:5432/playmate_test",               # 호스트 인코딩
    "postgresql://u:p@127.0.0.1:55432,55433/playmate_test",              # 다중 포트
    "postgresql://u:p@127.0.0.1:abc/playmate_test",                      # 잘못된 포트
    "postgresql://u:p@127.0.0.1:5432/playmate_test?hostaddr=10.0.0.5",   # 실제 연결 주소 덮어쓰기
    "postgresql://u:p@127.0.0.1:5432/playmate_test?dbname=playmate",
    "postgresql://u:p@127.0.0.1:5432/playmate_test?options=-c%20search_path%3Dx",
    "postgresql://u:p@127.0.0.1:5432/playmate_test?target_session_attrs=any",
])
def test_apply_refuses_non_local_test_db(url):
    # 공공 fixture 적용(apply_fixture)이 접속 전에 쓰는 안전장치. 접속 함수는 호출되지 않는다.
    environ = {} if url is None else {"PLAYMATE_LOCAL_TEST_DB_URL": url}
    with pytest.raises(importer.ApplyRefused) as refused:
        importer.require_local_test_db_url(environ)
    assert "u:p" not in str(refused.value)                          # 접속 정보는 메시지에 넣지 않는다


def test_apply_never_reads_dotenv_db_settings():
    # .env의 DB_* 값이 환경에 있어도 PLAYMATE_LOCAL_TEST_DB_URL 없이는 접속 대상을 만들지 않는다
    environ = {"DB_HOST": "db.example.com", "DB_NAME": "playmate", "DB_USER": "u", "DB_PASSWORD": "p"}
    with pytest.raises(importer.ApplyRefused, match="PLAYMATE_LOCAL_TEST_DB_URL가 없습니다"):
        importer.require_local_test_db_url(environ)


@pytest.mark.parametrize("name", ["PGSERVICE", "PGSERVICEFILE"])
def test_apply_refuses_libpq_service_settings_before_connect(name):
    # 서비스 파일은 다른 접속 파라미터를 끼워 넣을 수 있으므로 설정돼 있으면 접속 대상을 확정하지 않는다
    environ = {"PLAYMATE_LOCAL_TEST_DB_URL": SAFE_LOCAL_URL, name: "prod"}
    with pytest.raises(importer.ApplyRefused, match=name):
        importer.require_local_test_db_url(environ)


@pytest.mark.parametrize("url, host, hostaddr, port", [
    ("postgresql://u:p@127.0.0.1:55432/playmate_test", "127.0.0.1", "127.0.0.1", "55432"),
    ("postgresql://u:p@localhost/playmate_test", "localhost", "127.0.0.1", "5432"),
    ("postgresql://u:p@[::1]:55432/playmate_test", "::1", "::1", "55432"),
])
def test_local_url_becomes_explicit_loopback_params(url, host, hostaddr, port):
    params = importer.local_connection_params(url)
    assert (params["host"], params["hostaddr"], params["port"], params["dbname"]) == (host, hostaddr, port,
                                                                                      "playmate_test")
    assert (params["user"], params["password"]) == ("u", "p")


class FakeConnection:
    """가짜 드라이버 연결. peer는 실제 연결 주소(소켓 상대 주소)를 흉내 낸다. 실행한 SQL과 close 여부를 기록한다."""

    def __init__(self, hostaddr="127.0.0.1", port=55432, database="playmate_test"):
        self.peer = None if hostaddr is None else (hostaddr, port)
        self.database = database
        self.executed: list[str] = []
        self.closed = False

    def cursor(self):
        connection = self

        class Cursor:
            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def execute(self, sql, params=None):
                connection.executed.append(sql)

            def fetchone(self):
                return (connection.database,)

        return Cursor()

    def rollback(self):
        pass

    def commit(self):
        raise AssertionError("커밋하면 안 된다")

    def close(self):
        self.closed = True


def fake_driver(connection, calls):
    def connect(*args, **kwargs):
        calls.append((args, kwargs))
        return connection
    return connect


def fake_connect(url, connection, calls):
    return importer.connect_local_test_db(url, driver_connect=fake_driver(connection, calls),
                                          peer_of=lambda conn: conn.peer)


def test_connect_uses_explicit_params_so_pghostaddr_cannot_redirect(monkeypatch):
    # URL 문자열을 넘기지 않고 검증한 host·hostaddr·port·dbname을 직접 넘긴다 → PGHOST·PGHOSTADDR 등은 무시된다
    for name, value in {"PGHOSTADDR": "10.0.0.5", "PGHOST": "db.example.com", "PGPORT": "5432",
                        "PGDATABASE": "playmate"}.items():
        monkeypatch.setenv(name, value)
    connection, calls = FakeConnection(), []
    assert fake_connect(SAFE_LOCAL_URL, connection, calls) is connection
    ((args, kwargs),) = calls
    assert args == ()
    assert {k: kwargs[k] for k in ("host", "hostaddr", "port", "dbname")} == {
        "host": "127.0.0.1", "hostaddr": "127.0.0.1", "port": "55432", "dbname": "playmate_test"}
    assert not connection.closed


@pytest.mark.parametrize("name", ["PGSERVICE", "PGSERVICEFILE"])
def test_connect_refuses_process_service_env_before_driver_call(monkeypatch, name):
    monkeypatch.setenv(name, "prod")
    calls = []
    with pytest.raises(importer.ApplyRefused):
        fake_connect(SAFE_LOCAL_URL, FakeConnection(), calls)
    assert calls == []


@pytest.mark.parametrize("connection, sql_count", [
    (FakeConnection(hostaddr="10.0.0.5"), 0),          # 실제 연결 주소가 루프백이 아님
    (FakeConnection(hostaddr="::1"), 0),               # 검증한 루프백 주소와 다름
    (FakeConnection(hostaddr=None), 0),                # 연결 주소를 알 수 없음
    (FakeConnection(port=5432), 0),                    # 검증한 포트와 다름
    (FakeConnection(database="playmate"), 1),          # 이름에 test 없음
    (FakeConnection(database="other_test"), 1),        # 검증한 DB 이름과 다름
])
def test_post_connect_mismatch_closes_connection_and_writes_nothing(connection, sql_count):
    with pytest.raises(importer.ConnectedTargetRefused):
        fake_connect(SAFE_LOCAL_URL, connection, [])
    assert connection.closed
    assert connection.executed == ["SELECT current_database()"][:sql_count]      # 확인용 조회 외 SQL 없음


def test_post_connect_mismatch_through_connect_entry_writes_nothing(monkeypatch):
    # 공공 fixture 적용이 쓰는 connect_local_test_db: 실제 연결 대상이 다르면 확인 조회 외 SQL 없이 닫는다
    connection = FakeConnection(hostaddr="10.0.0.5")
    with pytest.raises(importer.ConnectedTargetRefused):
        fake_connect(SAFE_LOCAL_URL, connection, [])
    assert connection.closed and connection.executed == []


def test_connected_peer_reads_real_socket_address():
    # 실제 TCP 소켓(로컬 루프백끼리)의 상대 주소를 읽고, 소켓은 닫지 않는다 (외부 접속 없음)
    import socket

    server = socket.create_server(("127.0.0.1", 0))
    client = socket.create_connection(server.getsockname())
    accepted, _ = server.accept()
    try:
        class Holder:
            def fileno(self):
                return client.fileno()

        assert importer.connected_peer(Holder()) == server.getsockname()
        client.sendall(b"x")                                              # detach만 했으므로 여전히 열려 있다
        assert accepted.recv(1) == b"x"

        class Broken:
            def fileno(self):
                raise ValueError("closed")

        assert importer.connected_peer(Broken()) is None
    finally:
        for sock in (accepted, client, server):
            sock.close()


def test_synthetic_pattern_excludes_real_kakao_ids():
    assert importer.SYNTHETIC_PLACE_ID_PATTERN.fullmatch("9999990000000001")
    for real_like in ("2053195134", "999999", "99999912345", "1" * 20, "9999990000000001x"):
        assert not importer.SYNTHETIC_PLACE_ID_PATTERN.fullmatch(real_like)


# ---------------------------------------------------------------- 실제 원본 dry-run (선택) ------------------------
REAL_ZIP = os.getenv("PLAYMATE_RESTAURANT_SOURCE_ZIP")


@pytest.mark.skipif(not REAL_ZIP, reason="PLAYMATE_RESTAURANT_SOURCE_ZIP에 실제 원본 ZIP 경로가 있을 때만 (읽기 전용)")
def test_real_source_dry_run_matches_previous_analysis(capsys):
    result = importer.load_and_validate(Path(REAL_ZIP))
    assert (result.total_rows, result.valid_rows, len(result.errors)) == (6728, 6728, 0)
    statuses = {s: sum(r.business_status == s for r in result.rows) for s in ("LICENSE_ACTIVE", "CLOSED", "UNVERIFIED")}
    assert statuses == {"LICENSE_ACTIVE": 347, "CLOSED": 13, "UNVERIFIED": 6368}
    visible = [r for r in result.rows if r.initial_visibility == "VISIBLE"]
    by_category = {c: sum(r.category_code == c for r in visible) for c in importer.CATEGORY_CODES.values()}
    assert len(visible) == 124
    assert by_category == {"KOREAN": 35, "CAFE": 32, "GROUP_DINING": 17, "ETC": 13, "SNACK": 12,
                           "CHINESE": 8, "JAPANESE": 5, "WESTERN": 2}
    low_closed = sum(r.verification_result == "LOW_CONFIDENCE" and r.closed_date is not None for r in result.rows)
    assert low_closed == 118
    # 실제 원본 --apply는 DB 접속 전에 거부된다
    with pytest.raises(importer.ApplyRefused):
        importer.apply_to_local_test_db(result.rows, environ={"PLAYMATE_LOCAL_TEST_DB_URL": SAFE_LOCAL_URL},
                                        connect=_forbidden_connect)


def test_classify_counts_closure_hides_only_for_fresh_closed_over_visible():
    current = _row("2026-10-05 00:40:00")
    existing = {current.kakao_place_id: current.managed_values()}
    closed = dict(restaurant_status="CLOSED", verification_note="MATCHED / score=95.0 / distance=3.0m / closed=20250630")
    cases = [
        ("2026-11-01 00:00:00", closed, "VISIBLE", 1),     # 최신 CLOSED + 기존 VISIBLE → 숨김
        ("2026-11-01 00:00:00", closed, "HIDDEN", 0),      # 이미 숨김
        ("2026-10-01 00:00:00", closed, "VISIBLE", 0),     # 오래된 CLOSED는 숨기지 않음 (stale)
        ("2026-11-01 00:00:00", dict(verification_note="NOT_FOUND / score=None / distance=Nonem / closed=None"),
         "VISIBLE", 0),                                    # UNVERIFIED는 visibility 유지
    ]
    for collected, over, visibility, hides in cases:
        plan = importer.classify([_row(collected, **over)], existing, {current.kakao_place_id: visibility})
        assert plan.closure_hides == hides, (collected, visibility)
    # refreshed 경로(내용 같음): 기존이 CLOSED인데 VISIBLE인 예외 행도 숨김 대상
    closed_row = _row("2026-10-05 00:40:00", **closed)
    plan = importer.classify([_row("2026-11-01 00:00:00", **closed)], {closed_row.kakao_place_id: closed_row.managed_values()},
                             {closed_row.kakao_place_id: "VISIBLE"})
    assert (len(plan.refreshes), plan.closure_hides) == (1, 1)
