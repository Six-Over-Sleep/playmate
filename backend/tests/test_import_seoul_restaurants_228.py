"""8단계 실제 원본 적재 도구: 승인 파일·원본 일치·검수 목록·접속 전 거부 (DB 없음)."""

import csv
import json
from datetime import datetime

import pytest

from database.scripts import import_seoul_restaurants as real
from database.scripts import prepare_restaurants as prep
from tests.seoul_real_source import (
    APPROVED,
    CAFE,
    COLLECTED,
    CONVENIENCE,
    GENERAL,
    OTHER,
    REST,
    SNAPSHOT,
    EastMetersTransformer,
    initial_document,
    manifest_document,
    real_id,
    source_row,
    write_manifest,
    write_source,
)

NOW = datetime(2026, 12, 10, 12)
ENV = "PLAYMATE_LOCAL_TEST_DB_URL"
REHEARSAL = "postgresql://u:p@127.0.0.1:55432/restaurant_080_rehearsal_test_0123abcd"


def rows_basic():
    return [
        source_row(1),                                          # 후보
        source_row(2, business_type=CAFE, east_m=900),          # 후보 (900m)
        source_row(3, east_m=1200),                             # 반경 밖
        source_row(4, business_type=CONVENIENCE),               # 제외 업태
        source_row(5, business_type=OTHER),                     # 검수 대기 업태
        source_row(6, status=("03", "02"), closed="2026-09-01"),  # 폐업
        source_row(7, modified=None),                           # 최종수정일자 없음
    ]


@pytest.fixture
def source(tmp_path):
    return write_source(tmp_path / "general.csv", rows_basic())


def loaded(path, kind=GENERAL):
    return real.load_source(path, kind, EastMetersTransformer())


def parse(document):
    return real.parse_manifest(json.dumps(document, ensure_ascii=False).encode("utf-8"))


# ---------------------------------------------------------------------------------------------- 승인 파일 구조
def test_valid_manifest_binds_source_and_metadata(source):
    approval = parse(manifest_document(source, GENERAL, [real_id(1), real_id(2)]))
    parsed, prepared = loaded(source)
    real.verify_manifest(approval, parsed, prepared, now=NOW)
    assert approval.approved_ids == {real_id(1), real_id(2)}
    assert (approval.snapshot_at, approval.collected_at, approval.approved_at) == (SNAPSHOT, COLLECTED, APPROVED)
    history = approval.history()
    assert history["dataset_id"] == "OA-16094" and history["approved_count"] == 2
    assert set(history) >= {"manifest_sha256", "approved_ids_sha256", "approved_by", "snapshot_basis_type"}


@pytest.mark.parametrize(("change", "message"), [
    (lambda d: d["supplier_snapshot"].update(at=None), "supplier_snapshot.at"),
    (lambda d: d["supplier_snapshot"].pop("at"), "supplier_snapshot must have"),
    (lambda d: d["supplier_snapshot"].update(basis_reference=""), "basis_reference"),
    (lambda d: d["supplier_snapshot"].update(basis_reference="다운로드"), "basis_reference"),
    (lambda d: d["supplier_snapshot"].update(basis_type="DOWNLOAD_TIME"), "basis_type"),
    (lambda d: d["supplier_snapshot"].update(basis_type="FILE_MODIFIED_TIME"), "basis_type"),
    (lambda d: d["review"].update(approved_by=""), "approved_by"),
    (lambda d: d["review"].pop("approved_at"), "review must have"),
    (lambda d: d["source"].update(dataset_id="OA-16095"), "dataset_id"),
    (lambda d: d["source"].update(dataset_url="https://example.com/OA-16094"), "dataset_url"),
    (lambda d: d["source"].update(provider="카카오"), "provider"),
    (lambda d: d["source"].update(license="자유이용"), "license"),
    (lambda d: d["source"].update(source_kind="KAKAO"), "source_kind"),
    (lambda d: d["source"].update(file_sha256="A" * 64), "file_sha256"),
    (lambda d: d["source"].update(file_bytes=True), "file_bytes"),
    (lambda d: d["source"].update(collected_at="2026-10-31T09:00:00+09:00"), "collected_at"),
    (lambda d: d.update(manifest_version=1), "manifest_version"),     # 이전 이용조건 표기의 v1은 받지 않는다
    (lambda d: d.update(manifest_version=3), "manifest_version"),
    (lambda d: d.pop("mode"), "manifest must have"),
    (lambda d: d.update(mode="initial"), "mode must be one of"),
    (lambda d: d.update(mode=None), "mode must be one of"),
    (lambda d: d["supplier_snapshot"].update(basis_type="NONE_INITIAL_LOAD"), "basis_type"),  # SNAPSHOT에 INITIAL 근거
    (lambda d: d["source"].update(license="공공누리 제1유형(출처표시)"), "official usage terms"),
    (lambda d: d.update(manifest_version=True), "manifest_version"),
    (lambda d: d.update(extra="x"), "manifest must have"),
    (lambda d: d.update(approved_ids=[real_id(1), real_id(1)]), "duplicate approved IDs"),
    (lambda d: d.update(approved_ids=[1]), "approved_ids"),
    (lambda d: d.update(approved_ids="3170000"), "approved_ids"),
])
def test_manifest_structure_is_strict(source, change, message):
    document = manifest_document(source, GENERAL, [real_id(1)])
    change(document)
    with pytest.raises(real.ManifestError, match=message):
        parse(document)


@pytest.mark.parametrize("raw", [
    b'{"manifest_version": 1, "manifest_version": 1}',
    b'{"manifest_version": NaN}',
    b"\xff\xfe{}",
    b"[]",
])
def test_manifest_rejects_ambiguous_json(raw):
    with pytest.raises(real.ManifestError):
        real.parse_manifest(raw)


def test_manifest_size_limit(monkeypatch):
    monkeypatch.setattr(real, "MAX_MANIFEST_BYTES", 10)
    with pytest.raises(real.ManifestError, match="too large"):
        real.parse_manifest(b'{"manifest_version": 1}')


# ---------------------------------------------------------------------------------------------- 원본 일치 검증
@pytest.mark.parametrize(("approved", "reason"), [
    ([real_id(99)], "not_in_source"),
    ([real_id(1, REST)], "not_in_source"),
    ([real_id(3)], "outside_1km"),
    ([real_id(4)], "business_type_excluded"),
    ([real_id(5)], "business_type_review"),
    ([real_id(6)], "not_active_license"),
    ([real_id(7)], "missing_modified_at"),
])
def test_approved_ids_must_be_current_candidates(source, approved, reason):
    approval = parse(manifest_document(source, GENERAL, [real_id(1), *approved]))
    with pytest.raises(real.ManifestError, match=reason):
        real.verify_manifest(approval, *loaded(source), now=NOW)


def test_quarantined_key_cannot_be_approved(tmp_path):
    rows = [source_row(1), source_row(2)]
    rows[1][1] = "가상\udc82식당"                      # 관리 필드 디코딩 손상 → 키 격리
    path = write_source(tmp_path / "damaged.csv", rows)
    approval = parse(manifest_document(path, GENERAL, [real_id(2)]))
    with pytest.raises(real.ManifestError, match="quarantined_key"):
        real.verify_manifest(approval, *loaded(path), now=NOW)


def test_manifest_from_other_file_or_kind_is_refused(tmp_path, source):
    other = write_source(tmp_path / "other.csv", [*rows_basic(), source_row(8)])
    approval = parse(manifest_document(other, GENERAL, [real_id(1)]))
    with pytest.raises(real.ManifestError, match="hash, size or row count"):
        real.verify_manifest(approval, *loaded(source), now=NOW)
    rest = write_source(tmp_path / "rest.csv", [source_row(1, kind=REST)])
    approval = parse(manifest_document(rest, REST, [real_id(1, REST)]))
    with pytest.raises(real.ManifestError, match="source_kind"):
        real.verify_manifest(approval, *loaded(source), now=NOW)


@pytest.mark.parametrize(("times", "message"), [
    ({"snapshot": COLLECTED.replace(hour=10)}, "snapshot <= collected_at <= approved_at"),
    ({"approved_at": COLLECTED.replace(hour=8)}, "collected_at <= approved_at"),
    ({"snapshot": datetime(2026, 9, 1)}, "changed after the stated supplier snapshot"),
    ({"snapshot": datetime(2026, 9, 1), "collected": datetime(2026, 9, 2), "approved_at": datetime(2026, 9, 3)},
     "changed after collected_at"),
    ({"approved_at": datetime(2026, 12, 11)}, "in the future"),
])
def test_snapshot_times_must_be_consistent(source, times, message):
    approval = parse(manifest_document(source, GENERAL, [real_id(1)], **times))
    with pytest.raises(real.ManifestError, match=message):
        real.verify_manifest(approval, *loaded(source), now=NOW)


def test_real_loader_refuses_reserved_fixture_ids(tmp_path):
    row = source_row(1)
    row[0] = "PM-SEOUL-FIXTURE-0000000001"
    path = write_source(tmp_path / "fixture.csv", [row])
    with pytest.raises(real.ApplyRefused, match="fixture IDs"):
        loaded(path)


# ---------------------------------------------------------------------------------------------- 검수 목록
def test_spreadsheet_formula_cells_are_neutralised():
    assert [real.spreadsheet_safe(v) for v in ("=1+1", "+82", "-3", "@SUM(A1)", "\t=x", "\r=x", "가게", None, 7)] == [
        "'=1+1", "'+82", "'-3", "'@SUM(A1)", "'\t=x", "'\r=x", "가게", "", "7"]


def test_review_lists_split_candidates_pending_and_excluded(tmp_path):
    general = write_source(tmp_path / "general.csv", [
        *rows_basic(),
        source_row(8, name="=HYPERLINK(\"http://x\")", road="서울특별시 금천구 가산디지털1로 1, 2층 (가산동)"),
        source_row(9, name="가상식당 1 본점", road="서울특별시 금천구 가산디지털1로 1, 3층 (가산동)"),
        source_row(10, name="(주)가상푸드 구내식당", east_m=500),
    ])
    rest = write_source(tmp_path / "rest.csv", [source_row(1, kind=REST, name="가상식당 1", business_type=CAFE)])
    out = tmp_path / "review"
    summary = real.build_review([(GENERAL, general), (REST, rest)], out, EastMetersTransformer())
    assert {name: item["rows"] for name, item in summary["lists"].items()} == {
        "candidate": 6, "pending": 2, "excluded": 1}
    candidates = (out / "restaurant_candidates.csv").read_bytes()
    assert candidates.startswith(b"\xef\xbb\xbf")
    rows = list(csv.DictReader(candidates.decode("utf-8-sig").splitlines()))
    assert list(rows[0]) == list(real.CANDIDATE_COLUMNS)
    assert {row["공개 승인 여부"] for row in rows} == {"N"}
    assert all("실제 영업 여부는 미확인" in row["자동 판정"] for row in rows)
    assert all(row["카카오맵 검색 링크"].startswith("https://map.kakao.com/link/search/") for row in rows)
    by_id = {(row["source_kind"], row["source_record_id"]): row for row in rows}
    assert by_id[(GENERAL, real_id(8))]["사업장명"].startswith("'=")
    # 같은 건물(가산디지털1로 1)의 유사 상호, 다른 출처의 같은 상호는 표시만 하고 병합하지 않는다
    assert by_id[(GENERAL, real_id(1))]["중복 의심 그룹"] and by_id[(GENERAL, real_id(9))]["중복 의심 그룹"]
    assert by_id[(REST, real_id(1, REST))]["중복 의심 그룹"]
    assert "구내식당·위탁급식" in by_id[(GENERAL, real_id(10))]["운영자 확인 표시"]
    header = (out / "restaurant_review_pending.csv").read_text(encoding="utf-8-sig").splitlines()[0]
    assert "공개 승인 여부" not in header and "전화" not in header
    assert "전화" not in candidates.decode("utf-8-sig") and "02-000-0000" not in candidates.decode("utf-8-sig")
    assert summary["sources"][GENERAL]["sha256"] == prep.read_source(general, GENERAL).sha256


def test_review_output_must_stay_outside_repository():
    with pytest.raises(real.ApplyRefused, match="outside the repository"):
        real.outside_repository(real.ROOT / "docs" / "review")
    with pytest.raises(real.ApplyRefused, match="outside the repository"):
        real.outside_repository(real.ROOT)


def reviewed_csv(path, records):
    with path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(real.CANDIDATE_COLUMNS)
        for kind, key, sha, decision in records:
            row = dict.fromkeys(real.CANDIDATE_COLUMNS, "")
            row.update({"source_kind": kind, "source_record_id": key, "source_sha256": sha, "공개 승인 여부": decision})
            writer.writerow(row.values())
    return path


def test_build_manifest_reads_only_explicit_yes(tmp_path, source):
    sha = prep.read_source(source, GENERAL).sha256
    reviewed = reviewed_csv(tmp_path / "reviewed.csv", [
        (GENERAL, real_id(1), sha, "Y"), (GENERAL, real_id(2), sha, "n"), (GENERAL, real_id(4), sha, ""),
        (REST, real_id(1, REST), "0" * 64, "Y"),
    ])
    approval = real.build_manifest(
        kind=GENERAL, source_path=source, reviewed_path=reviewed, out_path=tmp_path / "manifest.json",
        collected_at=COLLECTED.strftime("%Y-%m-%d %H:%M:%S"), snapshot_at=SNAPSHOT.strftime("%Y-%m-%d %H:%M:%S"),
        basis_type="SUPPLIER_PUBLISHED", basis_reference="공식 데이터셋 페이지의 기준일 표기 (테스트 합성)",
        approved_by="검수자", approved_at=APPROVED.strftime("%Y-%m-%d %H:%M:%S"),
        transformer=EastMetersTransformer(), now=NOW)
    assert approval.approved_ids == {real_id(1)}
    assert real.parse_manifest((tmp_path / "manifest.json").read_bytes()) == approval
    with pytest.raises(FileExistsError):          # 승인 파일을 덮어쓰지 않는다
        real.build_manifest(
            kind=GENERAL, source_path=source, reviewed_path=reviewed, out_path=tmp_path / "manifest.json",
            collected_at="2026-10-31 09:00:00", snapshot_at="2026-10-30 06:00:00", basis_type="SUPPLIER_PUBLISHED",
            basis_reference="공식 데이터셋 페이지의 기준일 표기", approved_by="검수자",
            approved_at="2026-11-01 18:00:00",
            transformer=EastMetersTransformer(), now=NOW)


@pytest.mark.parametrize(("records", "message"), [
    ([(GENERAL, real_id(1), "SHA", "예")], "Y, N or blank"),
    ([(GENERAL, real_id(1), "0" * 64, "Y")], "source_sha256 differs"),
    ([(GENERAL, real_id(1), "SHA", "Y"), (GENERAL, real_id(1), "SHA", "Y")], "duplicate approved IDs"),
])
def test_reviewed_list_problems_are_refused(tmp_path, source, records, message):
    sha = prep.read_source(source, GENERAL).sha256
    path = reviewed_csv(tmp_path / "reviewed.csv", [(k, i, sha if s == "SHA" else s, d) for k, i, s, d in records])
    with pytest.raises(real.ManifestError, match=message):
        real.approved_ids_from_review(path, GENERAL, sha)


def test_reviewed_list_must_be_utf8(tmp_path):
    path = tmp_path / "reviewed.csv"
    path.write_bytes("source_kind,공개 승인 여부\n".encode("cp949"))
    with pytest.raises(real.ManifestError, match="UTF-8"):
        real.approved_ids_from_review(path, GENERAL, "0" * 64)


# ---------------------------------------------------------------------------------------------- 실행 경로
@pytest.fixture
def no_io(monkeypatch):
    monkeypatch.setattr(real, "read_source", lambda *a: pytest.fail("source must not be read"))
    monkeypatch.setattr(real, "connect_local_test_db", lambda *a: pytest.fail("must not connect"))
    monkeypatch.setattr(real, "make_transformer", EastMetersTransformer)


def apply_args(source, manifest, *extra):
    return ["apply", "--source-kind", GENERAL, "--source", str(source), "--manifest", str(manifest), *extra]


@pytest.mark.parametrize(("extra", "message"), [
    (["--target", "production"], "accepts only an INITIAL manifest"),
    (["--execute", "--target", "production"], "--report"),
    (["--execute", "--target", "production", "--approve-manifest-sha256", "a" * 64], "--report"),
])
def test_incomplete_production_request_is_refused_before_reading_or_connecting(tmp_path, no_io, capsys, extra,
                                                                              message):
    """운영 대상은 9단계에서 INITIAL 전용으로 열렸다. 필수 플래그가 빠지면 입력을 읽거나 접속하기 전에 거부한다
    (자세한 운영 경로 검사는 test_restaurant_import_production_228.py)."""
    environ = {ENV: "postgresql://u:p@db.example.com:5432/playmate"}
    assert real.main(apply_args(tmp_path / "x.csv", tmp_path / "m.json", *extra), environ=environ) == 2
    err = capsys.readouterr().err
    assert message in err and "db.example.com" not in err


@pytest.mark.parametrize(("extra", "environ", "message"), [
    ([], {ENV: REHEARSAL}, "--approve-manifest-sha256"),
    (["--approve-manifest-sha256", "xyz"], {ENV: REHEARSAL}, "--approve-manifest-sha256"),
    (["--approve-manifest-sha256", "a" * 64], {}, ENV),
    (["--approve-manifest-sha256", "a" * 64], {ENV: "postgresql://u:secret@db.example.com/restaurant_test"}, "로컬"),
    (["--approve-manifest-sha256", "a" * 64], {ENV: "postgresql://u:p@127.0.0.1:55432/playmate_test"}, "rehearsal"),
    (["--approve-manifest-sha256", "a" * 64],
     {ENV: "postgresql://u:p@127.0.0.1:55432/restaurant_073_test_0123abcd"}, "rehearsal"),
    (["--approve-manifest-sha256", "a" * 64],
     {ENV: "postgresql://u:p@127.0.0.1:5432/restaurant_080_rehearsal_test_0123abcd"}, "rehearsal"),
    (["--approve-manifest-sha256", "a" * 64], {ENV: REHEARSAL, "PGSERVICE": "prod"}, "PGSERVICE"),
])
def test_execute_target_checks_run_before_reading_input(tmp_path, no_io, capsys, extra, environ, message):
    assert real.main(apply_args(tmp_path / "x.csv", tmp_path / "m.json", "--execute", *extra), environ=environ) == 2
    err = capsys.readouterr().err
    assert message in err and "secret" not in err


def test_execute_refuses_changed_manifest_before_reading_source(tmp_path, source, no_io, capsys):
    manifest, digest = write_manifest(tmp_path / "m.json", manifest_document(source, GENERAL, [real_id(1)]))
    manifest.write_bytes(manifest.read_bytes() + b" ")
    code = real.main(apply_args(source, manifest, "--execute", "--approve-manifest-sha256", digest),
                     environ={ENV: REHEARSAL})
    assert code == 2 and "manifest hash differs" in capsys.readouterr().err


def test_default_apply_is_db_free_verification(tmp_path, source, monkeypatch, capsys):
    monkeypatch.setattr(real, "connect_local_test_db", lambda *a: pytest.fail("dry-run must not connect"))
    monkeypatch.setattr(real, "make_transformer", EastMetersTransformer)
    manifest, digest = write_manifest(tmp_path / "m.json", manifest_document(source, GENERAL, [real_id(1)]))
    report = tmp_path / "report.json"
    assert real.main(apply_args(source, manifest, "--report", str(report)),
                     environ={ENV: "postgresql://u:p@db.example.com/prod"}) == 0
    result = json.loads(capsys.readouterr().out)
    assert result == json.loads(report.read_text(encoding="utf-8"))
    assert (result["status"], result["db_connection"], result["manifest_sha256"]) == ("verified", False, digest)
    assert (result["approved_count"], result["candidates"]) == (1, 2)


def test_report_path_inside_repository_is_refused(tmp_path, source, no_io, capsys):
    code = real.main(apply_args(source, tmp_path / "m.json", "--report", str(real.ROOT / "report.json")))
    assert code == 2 and "outside the repository" in capsys.readouterr().err


# ---------------------------------------------------------------------------------------------- 이용조건·최초 적재
def test_official_usage_terms_are_recorded_without_kogl_claim(tmp_path, source):
    # 공식 데이터셋 페이지(OA-16094·OA-16095) '이용허락범위' 표기. 공공누리 유형 표기는 근거가 없다
    assert real.LICENSE == "이용허락범위 제한 없음" and "공공누리" not in real.LICENSE
    assert "2026-12-10" in real.LICENSE_BASIS
    document = manifest_document(source, GENERAL, [real_id(1)])
    assert document["source"]["license"] == real.LICENSE
    rest = write_source(tmp_path / "rest.csv", [source_row(1, kind=REST, business_type=CAFE)])
    summary = real.build_review([(GENERAL, source), (REST, rest)], tmp_path / "review", EastMetersTransformer())
    assert {item["license"] for item in summary["datasets"].values()} == {real.LICENSE}
    assert "공공누리" not in (tmp_path / "review" / "review_summary.json").read_text(encoding="utf-8")


def test_initial_manifest_states_unverified_snapshot(source):
    approval = parse(initial_document(source, GENERAL, [real_id(1)]))
    assert (approval.mode, approval.snapshot_at, approval.snapshot_basis_type) == (
        "INITIAL", None, "NONE_INITIAL_LOAD")
    real.verify_manifest(approval, *loaded(source), now=NOW)
    history = approval.history()
    assert (history["mode"], history["snapshot_basis_type"]) == ("INITIAL", "NONE_INITIAL_LOAD")
    assert "미확인" in history["snapshot_basis_reference"]


@pytest.mark.parametrize(("change", "message"), [
    (lambda d: d["supplier_snapshot"].update(at="2026-10-30 06:00:00"), "supplier_snapshot.at = null"),
    (lambda d: d["supplier_snapshot"].update(basis_type="SUPPLIER_CONFIRMATION"), "NONE_INITIAL_LOAD"),
    (lambda d: d["supplier_snapshot"].update(basis_type="DOWNLOAD_TIME"), "NONE_INITIAL_LOAD"),
    (lambda d: d["supplier_snapshot"].update(basis_reference=""), "basis_reference"),
    (lambda d: d["review"].update(approved_by=""), "approved_by"),
    (lambda d: d["source"].update(file_sha256="A" * 64), "file_sha256"),
    (lambda d: d["source"].update(license="공공누리 제1유형(출처표시)"), "official usage terms"),
])
def test_initial_manifest_structure_is_strict(source, change, message):
    document = initial_document(source, GENERAL, [real_id(1)])
    change(document)
    with pytest.raises(real.ManifestError, match=message):
        parse(document)


@pytest.mark.parametrize(("approved", "times", "message"), [
    ([real_id(3)], {}, "outside_1km"),
    ([real_id(5)], {}, "business_type_review"),
    ([real_id(7)], {}, "missing_modified_at|business_type"),
    ([real_id(1)], {"approved_at": COLLECTED.replace(hour=8)}, "collected_at <= approved_at"),
    ([real_id(1)], {"collected": datetime(2026, 9, 2), "approved_at": datetime(2026, 9, 3)},
     "changed after collected_at"),
    ([real_id(1)], {"approved_at": datetime(2026, 12, 11)}, "in the future"),
])
def test_initial_manifest_keeps_candidate_and_time_checks(source, approved, times, message):
    # 스냅샷 시각과 행 시각 비교만 빠지고, 후보 조건·수집/승인 시각·행 수정 시각 검증은 그대로다
    approval = parse(initial_document(source, GENERAL, approved, **times))
    with pytest.raises(real.ManifestError, match=message):
        real.verify_manifest(approval, *loaded(source), now=NOW)


@pytest.mark.parametrize(("initial_manifest", "flag"), [(True, False), (False, True)])
def test_initial_mode_and_flag_must_match_before_connecting(tmp_path, source, monkeypatch, capsys,
                                                            initial_manifest, flag):
    monkeypatch.setattr(real, "connect_local_test_db", lambda *a: pytest.fail("must not connect"))
    monkeypatch.setattr(real, "make_transformer", EastMetersTransformer)
    build = initial_document if initial_manifest else manifest_document
    manifest, digest = write_manifest(tmp_path / "m.json", build(source, GENERAL, [real_id(1)]))
    extra = ["--initial-load"] if flag else []
    for execute in ([], ["--execute", "--approve-manifest-sha256", digest]):
        assert real.main(apply_args(source, manifest, *execute, *extra), environ={ENV: REHEARSAL}) == 2
        assert "--initial-load" in capsys.readouterr().err


def test_initial_dry_run_is_db_free_and_reports_unverified_snapshot(tmp_path, source, monkeypatch, capsys):
    monkeypatch.setattr(real, "connect_local_test_db", lambda *a: pytest.fail("dry-run must not connect"))
    monkeypatch.setattr(real, "make_transformer", EastMetersTransformer)
    manifest, digest = write_manifest(tmp_path / "m.json", initial_document(source, GENERAL, [real_id(1)]))
    assert real.main(apply_args(source, manifest, "--initial-load"), environ={}) == 0
    result = json.loads(capsys.readouterr().out)
    assert (result["status"], result["db_connection"], result["mode"]) == ("verified", False, "INITIAL")
    assert (result["supplier_snapshot"], result["manifest_sha256"]) == ("unverified", digest)
    assert "--initial-load" in result["next"]


def test_build_initial_manifest(tmp_path, source):
    sha = prep.read_source(source, GENERAL).sha256
    reviewed = reviewed_csv(tmp_path / "reviewed.csv", [(GENERAL, real_id(1), sha, "Y")])
    common = dict(kind=GENERAL, source_path=source, reviewed_path=reviewed, collected_at="2026-10-31 09:00:00",
                  approved_by="검수자", approved_at="2026-11-01 18:00:00", transformer=EastMetersTransformer(),
                  now=NOW)
    approval = real.build_manifest(out_path=tmp_path / "initial.json", snapshot_at=None, basis_type=None,
                                   basis_reference=None, initial_load=True, **common)
    assert (approval.mode, approval.snapshot_at, approval.approved_ids) == ("INITIAL", None, {real_id(1)})
    document = json.loads((tmp_path / "initial.json").read_text(encoding="utf-8"))
    assert document["supplier_snapshot"] == {"at": None, "basis_type": "NONE_INITIAL_LOAD",
                                             "basis_reference": real.INITIAL_BASIS_REFERENCE}
    # 최초 적재에 스냅샷 시각을 섞거나, 일반 적재에서 시각을 빼면 만들지 않는다
    with pytest.raises(real.ManifestError, match="does not take supplier snapshot"):
        real.build_manifest(out_path=tmp_path / "x.json", snapshot_at="2026-10-30 06:00:00", basis_type=None,
                            basis_reference=None, initial_load=True, **common)
    with pytest.raises(real.ManifestError, match="--initial-load for an empty source"):
        real.build_manifest(out_path=tmp_path / "y.json", snapshot_at=None, basis_type="SUPPLIER_PUBLISHED",
                            basis_reference="공식 데이터셋 페이지 표기", **common)
    assert not (tmp_path / "x.json").exists() and not (tmp_path / "y.json").exists()
