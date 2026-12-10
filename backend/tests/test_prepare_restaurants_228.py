import builtins
import csv
import hashlib
import io
import json
from datetime import datetime

import pytest

from database.scripts import prepare_restaurants as prep


def values(**over):
    row = dict(zip(prep.FIELDS, (
        "0000001-101-2000-00001", "육개장", "서울 금천구 가산디지털1로 25", "", "한식", "01", "01", "",
        "2026-11-01 12:00:00", "2026-11-02 12:00:00", "190000", "440000",
    )))
    row.update(over)
    return list(row.values())


def write_csv(tmp_path, rows, header=prep.FIELDS):
    path = tmp_path / "source.csv"
    stream = io.StringIO(newline="")
    writer = csv.writer(stream)
    writer.writerow(header)
    writer.writerows(rows)
    path.write_bytes(stream.getvalue().encode("cp949", errors="surrogateescape"))
    return path


def read(path):
    return prep.read_source(path, "SEOUL_GENERAL")


@pytest.mark.parametrize(("header", "reason"), [
    (prep.FIELDS[:-1], "missing_headers"),
    ((*prep.FIELDS, " 관리번호 "), "duplicate_header"),
])
def test_required_and_duplicate_headers(tmp_path, header, reason):
    with pytest.raises(prep.SourceError, match=reason):
        read(write_csv(tmp_path, [values()], header))


def test_empty_file_and_header_only(tmp_path):
    path = tmp_path / "empty.csv"
    path.touch()
    with pytest.raises(prep.SourceError, match="empty_file"):
        read(path)
    with pytest.raises(prep.SourceError, match="empty_file_body"):
        read(write_csv(tmp_path, []))


def test_row_width_and_quoted_records(tmp_path):
    path = write_csv(tmp_path, [
        values()[:-1], values(도로명주소="서울, 금천구", extra=""), values(관리번호="2", extra="first\nsecond"),
    ], (*prep.FIELDS, "부가정보"))
    result = read(path)
    assert result.errors == {"row_width": 1}
    assert result.counts["resolved_rows"] == 2


def test_malformed_quote_is_a_file_error(tmp_path):
    path = write_csv(tmp_path, [])
    with path.open("ab") as stream:
        stream.write(b'"unterminated,row\n')
    with pytest.raises(prep.SourceError, match="invalid_csv"):
        read(path)


def test_size_and_logical_record_limits(tmp_path, monkeypatch):
    path = write_csv(tmp_path, [values(extra="x" * 120 + "\n" + "y" * 120)], (*prep.FIELDS, "부가정보"))
    with monkeypatch.context() as patch:
        patch.setattr(prep, "MAX_FILE_BYTES", 1)
        with pytest.raises(prep.SourceError, match="invalid_file_or_size"):
            read(path)
    monkeypatch.setattr(prep, "MAX_RECORD_CHARS", 240)
    with pytest.raises(prep.SourceError, match="csv_record_too_large"):
        read(path)


def test_encoding_tracks_unused_managed_and_identifier_damage(tmp_path):
    bad = "\udc82"
    path = write_csv(tmp_path, [
        values(extra=bad), values(관리번호="2", 사업장명=bad, extra=""),
        values(관리번호=bad, extra=""), values(관리번호="2", extra=""),
    ], (*prep.FIELDS, "부가정보"))
    original = path.read_bytes()
    result = read(path)
    assert result.counts["damaged_bytes"] == 3
    assert result.counts["damaged_unused_fields_only_accepted"] == 1
    assert result.counts["damaged_quarantined_rows"] == 2
    assert result.counts["unidentified_rows"] == 1
    assert result.counts["duplicate_extra_rows_identified"] == 1
    assert result.errors == {"damaged_managed_field": 1, "damaged_identifier": 1}
    assert result.held_keys == {"2": "invalid_row_for_key"}
    assert result.encoding_fields == {"unused_or_unknown": 1, "사업장명": 1, "관리번호": 1}
    assert result.sha256 == hashlib.sha256(original).hexdigest()
    assert path.read_bytes() == original


@pytest.mark.parametrize("identifier", ["", "　", "0\t1", "x\x7f", "x" * 65])
def test_reject_invalid_identifier(identifier):
    with pytest.raises(prep.RowError, match="invalid_identifier"):
        prep.parse_row(values(관리번호=identifier), "SEOUL_REST")


def test_identifiers_are_strings_and_scoped_per_source(tmp_path):
    path = write_csv(tmp_path, [values()])
    general = read(path)
    rest = prep.read_source(path, "SEOUL_REST")
    key = "0000001-101-2000-00001"
    assert general.rows[key].source_record_id == rest.rows[key].source_record_id == key
    assert general.rows[key].source_kind != rest.rows[key].source_kind


def test_duplicates_are_deterministic_and_keep_same_name_other_id(tmp_path):
    old = values(관리번호="1", 최종수정일자="2026-10-01 12:00:00")
    new = values(관리번호="1", 사업장명="새 식당")
    refresh = values(관리번호="1", 사업장명="새 식당", 데이터갱신일자="2026-11-03 12:00:00")
    same_name = values(관리번호="2", 사업장명="새 식당")
    rows = [old, new, refresh, same_name]
    forward = read(write_csv(tmp_path, rows))
    backward = read(write_csv(tmp_path, reversed(rows)))
    assert forward.rows == backward.rows
    assert forward.rows["1"].source_updated_at == datetime(2026, 11, 3, 12)
    assert forward.counts["identical_duplicate_rows_removed"] == 1
    assert forward.counts["older_version_rows_removed"] == 1
    assert set(forward.rows) == {"1", "2"}


@pytest.mark.parametrize(("over", "reason"), [
    ({"사업장명": "다른 식당", "데이터갱신일자": "2026-11-03 12:00:00"}, "same_version_conflict"),
    ({"최종수정일자": ""}, "missing_duplicate_version"),
    ({"최종수정일자": "bad"}, "invalid_row_for_key"),
])
def test_uncertain_duplicate_is_held_in_either_order(tmp_path, over, reason):
    rows = [values(관리번호="1"), values(관리번호="1", **over)]
    for ordered in (rows, list(reversed(rows))):
        result = read(write_csv(tmp_path, ordered))
        assert result.rows == {}
        assert result.held_keys == {"1": reason}


BAD = "\udc82"      # CP949로 해독할 수 없는 바이트


@pytest.mark.parametrize(("over", "expected"), [
    # 사업장명만 손상: 수정 시각·상태 코드는 독립적으로 판독한다
    ({"사업장명": BAD}, ("valid", datetime(2026, 11, 1, 12), False)),
    ({"사업장명": BAD, "영업상태코드": "03", "상세영업상태코드": "02"}, ("valid", datetime(2026, 11, 1, 12), True)),
    # 폐업일만 형식 오류인 폐업 행: 폐업 근거는 상태 코드로 인정
    ({"영업상태코드": "03", "상세영업상태코드": "02", "폐업일자": "2026-13-45"}, ("valid", datetime(2026, 11, 1, 12), True)),
    # 수정 시각 손상·형식 오류·공란은 임의 값으로 채우지 않는다
    ({"최종수정일자": BAD, "영업상태코드": "03", "상세영업상태코드": "02"}, ("unreadable", None, True)),
    ({"최종수정일자": "2026-11-31 12:00:00", "사업장명": BAD}, ("unreadable", None, False)),
    ({"최종수정일자": "", "사업장명": BAD}, ("missing", None, False)),
    # 상태 코드 하나라도 손상되면 폐업 근거로 인정하지 않는다
    ({"영업상태코드": "03", "상세영업상태코드": BAD}, ("valid", datetime(2026, 11, 1, 12), False)),
])
def test_quarantined_row_keeps_independent_evidence(tmp_path, over, expected):
    result = read(write_csv(tmp_path, [values(**over)]))
    assert result.rows == {} and list(result.held_keys) == ["0000001-101-2000-00001"]
    (record,) = result.held_records["0000001-101-2000-00001"]
    assert (record.modified_state, record.modified_at, record.closure_evidence) == expected


@pytest.mark.parametrize(("valid_version", "bad_version", "applied"), [
    ("2026-11-03 12:00:00", "2026-11-01 12:00:00", True),     # 정상 행이 엄격히 최신 → 정상 행 적용
    ("2026-11-01 12:00:00", "2026-11-03 12:00:00", False),    # 격리 행이 최신 → 과거 정상 행을 적용하지 않음
    ("2026-11-01 12:00:00", "2026-11-01 12:00:00", False),    # 같은 시각 → 확정하지 않음
    ("2026-11-03 12:00:00", "", False),                       # 격리 행 시각 미확인 → 비교 불가
])
def test_valid_and_quarantined_rows_of_same_key_are_order_independent(tmp_path, valid_version, bad_version, applied):
    rows = [values(사업장명="정상", 최종수정일자=valid_version), values(사업장명=BAD, 최종수정일자=bad_version)]
    results = [read(write_csv(tmp_path, ordered)) for ordered in (rows, list(reversed(rows)))]
    assert results[0].rows == results[1].rows and results[0].held_records == results[1].held_records
    result = results[0]
    key = "0000001-101-2000-00001"
    if applied:
        assert result.rows[key].name == "정상" and result.superseded_quarantine == {key: 1}
        assert key not in result.held_keys and result.counts["superseded_quarantine_rows"] == 1
    else:
        assert result.rows == {} and result.held_keys == {key: "invalid_row_for_key"}
        # 같은 키의 정상 행도 근거로 남는다 (버전 비교용)
        assert len(result.held_records[key]) == 2
        assert result.counts["parsed_rows_held"] == 1


def test_missing_version_and_conflicting_version_have_stable_reason(tmp_path):
    rows = [values(), values(사업장명="다른 식당"), values(최종수정일자="")]
    for ordered in (rows, list(reversed(rows))):
        result = read(write_csv(tmp_path, ordered))
        assert list(result.held_keys.values()) == ["missing_duplicate_version"]


@pytest.mark.parametrize(("status", "detail", "closed", "expected"), [
    ("01", "01", "", "LICENSE_ACTIVE"),
    ("03", "02", "", "CLOSED"),
    ("03", "02", "2026-02-03", "CLOSED"),
    ("01", "01", "2026-02-03", "UNVERIFIED"),
    ("03", "01", "", "UNVERIFIED"),
    ("", "01", "", "UNVERIFIED"),
])
def test_state_combinations(status, detail, closed, expected):
    row = prep.parse_row(values(영업상태코드=status, 상세영업상태코드=detail, 폐업일자=closed), "SEOUL_GENERAL")
    assert row.business_status == expected


@pytest.mark.parametrize(("over", "reason"), [
    ({"폐업일자": "2026-02-30"}, "invalid_closed_date"),
    ({"최종수정일자": "2026-02-03"}, "invalid_modified_at"),
    ({"데이터갱신일자": "2026-02-03 10:00:00+09:00"}, "invalid_updated_at"),
])
def test_invalid_date_is_quarantined(tmp_path, over, reason):
    assert read(write_csv(tmp_path, [values(**over)])).errors == {reason: 1}


@pytest.fixture(scope="module")
def transformer():
    pytest.importorskip("pyproj")
    return prep.make_transformer()


def test_5174_transform_uses_easting_then_northing(transformer):
    # The EPSG:5174 projection origin is around 127 E, 38 N after datum conversion.
    row = prep.parse_row(values(), "SEOUL_GENERAL")
    lon, lat = transformer.transform(200000, 500000)
    assert (lon, lat) == pytest.approx((127.0, 38.0), abs=0.02)
    prepared = prep.prepare_row(row, transformer)
    assert prepared.latitude == pytest.approx(37.463, abs=0.04)
    assert prepared.longitude == pytest.approx(126.889, abs=0.02)


@pytest.mark.parametrize(("exact", "rounded", "walk", "inside"), [
    (999.999, 1000, 15, True), (1000, 1000, 15, True), (1000.001, 1000, 15, False),
    (67.49, 67, 1, True), (67.50, 68, 2, True), (0, 0, 1, True),
])
def test_radius_and_display_are_separate(exact, rounded, walk, inside):
    assert prep.distance_fields(exact) == (rounded, walk, inside)


class CenterTransform:
    def transform(self, x, y):
        return prep.CENTER[1], prep.CENTER[0]


@pytest.mark.parametrize(("x", "y", "issue"), [
    ("", "", "missing"), ("0", "0", "invalid"), ("nan", "440000", "invalid"),
    ("190000", "inf", "invalid"), ("440000", "190000", "outside_expected_range"),
])
def test_coordinate_failures_preserve_closed_state(transformer, x, y, issue):
    row = prep.parse_row(values(**{"좌표정보(X)": x, "좌표정보(Y)": y,
                                  "영업상태코드": "03", "상세영업상태코드": "02"}), "SEOUL_GENERAL")
    prepared = prep.prepare_row(row, transformer)
    fields = prepared.fields_for_storage(collected_at=datetime(2026, 11, 30))
    assert prepared.coordinate_issue == issue
    assert fields["business_status"] == "CLOSED" and fields["visibility"] == "HIDDEN"
    assert fields["latitude"] is fields["distance_m"] is fields["source_snapshot_at"] is None


def test_outside_range_and_missing_version_remain_available_to_update(transformer):
    row = prep.parse_row(values(최종수정일자=""), "SEOUL_GENERAL")
    assert not prep.prepare_row(row, CenterTransform()).initial_candidate
    outside = prep.prepare_row(prep.parse_row(values(**{"좌표정보(X)": "195000"}), "SEOUL_GENERAL"), transformer)
    assert outside.exact_distance_m > 1000 and not outside.initial_candidate
    assert outside.license.source_record_id == row.source_record_id


@pytest.mark.parametrize(("business_type", "category", "policy"), [
    ("한식", "KOREAN", "allowlist"), ("전통찻집", "CAFE", "allowlist"),
    ("편의점", "ETC", "excluded"), ("정종/대포집/소주방", "ETC", "excluded"),
    ("호프/통닭", "ETC", "review"), ("구내식당", "ETC", "review"),
    ("신기한카페혼합", "ETC", "review"), ("", "ETC", "review"),
])
def test_category_and_suitability(business_type, category, policy):
    assert prep.classify_type(business_type) == (category, policy)


def test_dry_run_has_no_db_import_and_does_not_accept_apply(tmp_path, monkeypatch, capsys):
    path = write_csv(tmp_path, [values(), values(관리번호="2"), values(관리번호="3", 업태구분명="호프/통닭")])
    original_import = builtins.__import__

    def no_db_import(name, *args, **kwargs):
        assert name.split(".")[0] not in {"psycopg", "psycopg2", "sqlite3", "sqlalchemy"}
        return original_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", no_db_import)
    monkeypatch.setattr(prep, "make_transformer", CenterTransform)
    assert prep.main(["--general", str(path)]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["sources"]["SEOUL_GENERAL"]["decisions"] == {
        "initial_candidate": 2, "review:호프/통닭": 1,
    }
    assert report["same_name_address_review_within_1km"] == {"groups": 1, "keys": 3}
    with pytest.raises(SystemExit) as error:
        prep.main(["--general", str(path), "--apply"])
    assert error.value.code == 2
