"""12단계 정제 패키지: 로컬 생성(원본 파싱·승인 파일 검증)과 서버 측 DB 무접속 검증을 합성 자료로 확인한다.

DB에 접속하지 않는다. 원본은 tests.seoul_real_source의 합성 서울시 형식, 좌표 변환은 pyproj 없는 가짜 변환기다.
"""

import hashlib
import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from database.scripts import import_seoul_restaurants as real
from database.scripts import prepare_restaurants as prep
from database.scripts import restaurant_import_production as production
from database.scripts import restaurant_package as pkg

from tests.seoul_real_source import (
    CAFE,
    CONVENIENCE,
    GENERAL,
    OTHER,
    REST,
    EastMetersTransformer,
    initial_document,
    manifest_document,
    real_id,
    source_row,
    write_manifest,
    write_source,
)

REPO = Path(__file__).resolve().parents[2]
GENERATOR = {"tool": pkg.TOOL, "git_commit": "a" * 40, "git_dirty": False,
             "code_sha256": {name: "0" * 64 for name in pkg.CODE_FILES}, "pyproj": "3.8.0", "proj": "9.6.0"}


def rows():
    """후보 1·2·8, 반경 밖 3, 편의점 4, 기타 5, 폐업 6, 수정일 없음 7. 원본에는 전화번호 열이 함께 있다."""
    return [
        source_row(1), source_row(2, business_type=CAFE, east_m=900), source_row(3, east_m=1200),
        source_row(4, business_type=CONVENIENCE), source_row(5, business_type=OTHER),
        source_row(6, status=("03", "02"), closed="2026-09-01"), source_row(7, modified=None), source_row(8),
    ]


def build(tmp_path, source_rows=None, approved=(1, 2), *, kind=GENERAL, name="package", generator=GENERATOR,
          source=None):
    source = source or write_source(tmp_path / f"{name}.csv", source_rows or rows())
    manifest, manifest_sha = write_manifest(tmp_path / f"{name}-manifest.json",
                                            initial_document(source, kind, [real_id(n, kind) for n in approved]))
    out = tmp_path / f"{name}.json"
    summary = pkg.build_package(kind, source, manifest, out, approve_manifest_sha256=manifest_sha,
                                generator=generator, transformer=EastMetersTransformer())
    return SimpleNamespace(source=source, manifest=manifest, manifest_sha=manifest_sha, path=out, kind=kind,
                           sha=summary["package_sha256"], summary=summary)


def rewrite(package, mutate):
    """패키지를 변조해 다시 쓰고 새 해시를 돌려준다 (승인 해시를 다시 맞춘 변조: 의미 검사만 남는다)."""
    document = json.loads(package.path.read_text(encoding="utf-8"))
    mutate(document)
    data = json.dumps(document, ensure_ascii=False, sort_keys=True, indent=1).encode("utf-8")
    package.path.write_bytes(data)
    return hashlib.sha256(data).hexdigest()


def verify(package, *, approve=None, manifest_sha=None, kind=None):
    return pkg.verified_package(package.path, kind or package.kind, package.manifest,
                                approve_manifest_sha256=manifest_sha or package.manifest_sha,
                                approve_package_sha256=approve or package.sha, initial_load=True)


# ---------------------------------------------------------------------------------------------- 생성
def test_build_writes_only_approved_candidates_with_source_metadata(tmp_path):
    package = build(tmp_path)
    data = package.path.read_bytes()
    assert package.sha == hashlib.sha256(data).hexdigest() and package.summary["records"] == 2
    document = json.loads(data)
    assert [r["source_record_id"] for r in document["records"]] == [real_id(1), real_id(2)]
    assert document["source"]["file_sha256"] == hashlib.sha256(package.source.read_bytes()).hexdigest()
    assert document["source"]["dataset_id"] == "OA-16094" and document["source"]["license"] == real.LICENSE
    assert document["approval"]["manifest_sha256"] == package.manifest_sha
    assert document["mode"] == "INITIAL" and document["package_format_version"] == 1
    assert "sha256" not in json.dumps(document["approval"]).replace("_sha256", "")   # 자기 해시는 넣지 않는다
    text = data.decode("utf-8")
    assert "02-000-0000" not in text and "전화번호" not in text                       # 쓰지 않는 원본 열 제외


def test_package_rows_are_the_locally_prepared_rows(tmp_path):
    """기존 정제 결과 보존: 패키지로 다시 만든 행 = 원본 파싱·변환 결과 (저장할 값까지 동일)."""
    package = build(tmp_path)
    _, source, prepared, info = verify(package)
    approval = real.parse_manifest(package.manifest.read_bytes())
    _, local = real.load_source(package.source, GENERAL, EastMetersTransformer())
    for key in approval.approved_ids:
        assert prepared[key] == local[key]
        assert (prepared[key].fields_for_storage(collected_at=approval.collected_at)
                == local[key].fields_for_storage(collected_at=approval.collected_at))
    assert source.sha256 == hashlib.sha256(package.source.read_bytes()).hexdigest()
    assert source.counts["raw_rows"] == approval.input_rows and info["sha256"] == package.sha


def test_same_input_and_code_build_identical_bytes(tmp_path):
    first = build(tmp_path, name="first")
    second = build(tmp_path, name="second", source=first.source)
    assert first.path.read_bytes() == second.path.read_bytes() and first.sha == second.sha
    other = build(tmp_path, name="other", source=first.source, generator={**GENERATOR, "git_commit": "b" * 40})
    assert other.sha != first.sha                                                   # 코드 버전도 해시에 반영


def test_build_refuses_changed_source_or_manifest_and_bad_output(tmp_path):
    package = build(tmp_path)
    with pytest.raises(real.ManifestError, match="approved hash"):
        pkg.build_package(GENERAL, package.source, package.manifest, tmp_path / "x.json",
                          approve_manifest_sha256="0" * 64, generator=GENERATOR, transformer=EastMetersTransformer())
    changed = write_source(tmp_path / "changed.csv", [*rows(), source_row(9)])
    with pytest.raises(real.ManifestError, match="file hash"):
        pkg.build_package(GENERAL, changed, package.manifest, tmp_path / "y.json",
                          approve_manifest_sha256=package.manifest_sha, generator=GENERATOR,
                          transformer=EastMetersTransformer())
    package.path.write_text("old", encoding="utf-8")
    with pytest.raises(real.ApplyRefused, match="already exists"):
        pkg.build_package(GENERAL, package.source, package.manifest, package.path,
                          approve_manifest_sha256=package.manifest_sha, generator=GENERATOR,
                          transformer=EastMetersTransformer())
    assert package.path.read_text(encoding="utf-8") == "old"                        # 덮어쓰지 않는다
    with pytest.raises(real.ApplyRefused, match="outside the repository"):
        pkg.build_package(GENERAL, package.source, package.manifest, REPO / "package.json",
                          approve_manifest_sha256=package.manifest_sha, generator=GENERATOR,
                          transformer=EastMetersTransformer())
    assert not (REPO / "package.json").exists()


def test_build_refuses_an_approval_that_is_not_a_current_candidate(tmp_path):
    source = write_source(tmp_path / "s.csv", rows())
    for n, reason in ((3, "outside_1km"), (6, "not_active_license"), (4, "business_type_excluded")):
        manifest, digest = write_manifest(tmp_path / f"m{n}.json", initial_document(source, GENERAL, [real_id(n)]))
        with pytest.raises(real.ManifestError, match=reason):
            pkg.build_package(GENERAL, source, manifest, tmp_path / f"p{n}.json", approve_manifest_sha256=digest,
                              generator=GENERATOR, transformer=EastMetersTransformer())


def test_build_needs_an_initial_manifest(tmp_path):
    source = write_source(tmp_path / "s.csv", rows())
    manifest, digest = write_manifest(tmp_path / "m.json", manifest_document(source, GENERAL, [real_id(1)]))
    with pytest.raises(real.ManifestError, match="INITIAL"):
        pkg.build_package(GENERAL, source, manifest, tmp_path / "p.json", approve_manifest_sha256=digest,
                          generator=GENERATOR, transformer=EastMetersTransformer())


# ---------------------------------------------------------------------------------------------- 서버 측 검증
def test_verified_package_returns_the_approved_rows(tmp_path):
    package = build(tmp_path)
    approval, source, prepared, info = verify(package)
    assert set(prepared) == approval.approved_ids and all(p.initial_candidate for p in prepared.values())
    assert info["records"] == 2 and info["generator"] == GENERATOR and source.held_keys == {}


def test_hash_mismatches_are_refused(tmp_path):
    package = build(tmp_path)
    with pytest.raises(pkg.PackageError, match="approved package hash"):
        verify(package, approve="0" * 64)
    with pytest.raises(real.ManifestError, match="approved hash"):
        verify(package, manifest_sha="0" * 64)
    package.manifest.write_bytes(package.manifest.read_bytes().replace("테스트 검수자".encode(), "다른 검수자".encode()))
    with pytest.raises(real.ManifestError, match="approved hash"):
        verify(package)                                                               # 승인 파일 변조


def test_tampered_record_is_refused_by_the_approved_hash(tmp_path):
    """같은 승인 ID의 속성 변경: 규칙을 지키는 변경은 서버 의미 검사로는 알 수 없고 승인 해시로만 막힌다."""
    package = build(tmp_path)
    original = package.sha
    new = rewrite(package, lambda d: d["records"][0].update(name="다른 가게"))
    with pytest.raises(pkg.PackageError, match="approved package hash"):
        verify(package, approve=original)
    verify(package, approve=new)                       # 새 해시를 승인하면 통과: 원본과의 일치는 로컬 생성 단계의 책임


@pytest.mark.parametrize(("mutate", "message"), [
    (lambda d: d["records"].pop(), "1 missing"),
    (lambda d: d["records"].append({**d["records"][-1], "source_record_id": real_id(8)}), "1 not approved"),
    (lambda d: d["records"].insert(0, d["records"][0]), "without duplicates"),
    (lambda d: d["records"].reverse(), "sorted"),
    (lambda d: d.update(records=[]), "list of 1-"),
])
def test_record_set_must_equal_the_approved_ids(tmp_path, mutate, message):
    package = build(tmp_path)
    with pytest.raises(pkg.PackageError, match=message):
        verify(package, approve=rewrite(package, mutate))


@pytest.mark.parametrize(("change", "message"), [
    ({"latitude": 37.4782826508417}, "outside_1km"),                                        # 약 1.1km 북쪽
    ({"source_status_code": "03", "source_detail_status_code": "02", "closed_date": "2026-09-01"},
     "not_active_license"),
    ({"closed_date": "2026-09-01"}, "not_active_license"),                                  # 정상 코드 + 폐업일자
    ({"business_type": "호프"}, "business_type_excluded"),
    ({"business_type": "새 업태"}, "business_type_review"),
    ({"source_modified_at": None}, "missing_modified_at"),
    ({"source_modified_at": "2026-11-30 10:00:00"}, "changed after collected_at"),
])
def test_records_must_still_be_public_candidates(tmp_path, change, message):
    package = build(tmp_path)
    with pytest.raises(real.ManifestError, match=message):
        verify(package, approve=rewrite(package, lambda d: d["records"][0].update(change)))


@pytest.mark.parametrize(("change", "message"), [
    ({"latitude": "37.46"}, "decimal number"),
    ({"latitude": 37}, "decimal number"),
    ({"longitude": True}, "decimal number"),
    ({"latitude": 0.0}, "canonical"),                                                      # 서울 범위 밖 좌표
    ({"latitude": 37.4682826508417, "longitude": 126.75}, "outside_1km"),
    ({"name": 1}, "must be text"),
    ({"name": ""}, "missing_name"),
    ({"name": " 가상식당 1"}, "canonical"),
    ({"name": "가" * 101}, "invalid_name"),
    ({"road_address": ""}, "canonical"),
    ({"road_address": "주소\n줄바꿈"}, "invalid_road_address"),
    ({"source_record_id": None}, "must be text"),
    ({"x": "10.0 "}, "canonical"),
    ({"x": "abc"}, "canonical"),
    ({"closed_date": "2026/09/01"}, "invalid_closed_date"),
    ({"source_modified_at": "2026-10-01T10:00:00"}, "invalid_modified_at"),
    ({"phone": "02-000-0000"}, "exactly the keys"),
])
def test_invalid_record_values_are_refused(tmp_path, change, message):
    package = build(tmp_path)
    with pytest.raises(real.ManifestError, match=message):
        verify(package, approve=rewrite(package, lambda d: d["records"][0].update(change)))


@pytest.mark.parametrize(("mutate", "message"), [
    (lambda d: d.update(package_format_version=2), "package_format_version"),
    (lambda d: d.update(package_format_version=True), "package_format_version"),
    (lambda d: d.update(mode="SNAPSHOT"), "only for an INITIAL"),
    (lambda d: d.update(package_type="other"), "not a refined restaurant package"),
    (lambda d: d.update(source_kind=REST), "source_kind"),
    (lambda d: d.update(extra=1), "exactly the keys"),
    (lambda d: d["source"].update(file_sha256="0" * 64), "does not match the manifest"),
    (lambda d: d["source"].update(input_rows=1), "does not match the manifest"),
    (lambda d: d["source"].update(license="다른 조건"), "does not match the manifest"),
    (lambda d: d["approval"].update(approved_ids_sha256="0" * 64), "not built from this approval"),
    (lambda d: d["approval"].update(manifest_sha256="0" * 64), "not built from this approval"),
    (lambda d: d["generator"].update(git_commit="HEAD"), "generator"),
    (lambda d: d["generator"].update(git_dirty="no"), "generator"),
    (lambda d: d["generator"]["code_sha256"].pop("restaurant_package.py"), "generator"),
])
def test_invalid_package_fields_are_refused(tmp_path, mutate, message):
    package = build(tmp_path)
    with pytest.raises(real.ManifestError, match=message):
        verify(package, approve=rewrite(package, mutate))


@pytest.mark.parametrize(("text", "message"), [
    ('{"a": 1, "a": 2}', "duplicate JSON key"),
    ('{"a": NaN}', "invalid JSON constant"),
    ('{"a": Infinity}', "invalid JSON constant"),
    ("not json", "not valid UTF-8 JSON"),
    ("[]", "exactly the keys"),
])
def test_malformed_json_is_refused(tmp_path, text, message):
    package = build(tmp_path)
    package.path.write_text(text, encoding="utf-8")
    with pytest.raises(real.ManifestError, match=message):
        verify(package, approve=hashlib.sha256(text.encode()).hexdigest())


def test_size_and_record_limits(tmp_path, monkeypatch):
    package = build(tmp_path)
    monkeypatch.setattr(pkg, "MAX_PACKAGE_RECORDS", 1)
    with pytest.raises(pkg.PackageError, match="list of 1-1"):
        verify(package)
    monkeypatch.setattr(pkg, "MAX_PACKAGE_BYTES", 100)
    with pytest.raises(pkg.PackageError, match="too large"):
        verify(package)


def test_package_kind_must_match_the_command(tmp_path):
    package = build(tmp_path)
    with pytest.raises(real.ManifestError, match="source_kind"):
        verify(package, kind=REST)


def test_code_hashes_ignore_line_endings(tmp_path):
    for name, ending in (("lf", b"\n"), ("crlf", b"\r\n")):
        (tmp_path / name).mkdir()
        for file in pkg.CODE_FILES:
            (tmp_path / name / file).write_bytes(b"line one" + ending + b"line two" + ending)
    assert pkg.code_hashes(tmp_path / "lf") == pkg.code_hashes(tmp_path / "crlf")


# ---------------------------------------------------------------------------------------------- CLI
def no_source_parsing(monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("the package path must not parse a source file or convert coordinates")
    for module, names in ((real, ("read_source", "load_source", "make_transformer")),
                          (prep, ("read_source", "make_transformer"))):
        for name in names:
            monkeypatch.setattr(module, name, forbidden)


def package_args(package, *extra):
    return ["apply", "--target", "production", "--initial-load", "--source-kind", package.kind,
            "--package", str(package.path), "--manifest", str(package.manifest), *extra]


def test_package_dry_run_needs_no_source_parser_or_database(tmp_path, monkeypatch, capsys):
    package = build(tmp_path)
    no_source_parsing(monkeypatch)
    monkeypatch.setattr(real, "connect_production", lambda *a, **k: pytest.fail("must not connect"))
    code = real.main(package_args(package, "--approve-package-sha256", package.sha,
                                  "--approve-manifest-sha256", package.manifest_sha), environ={})
    out = json.loads(capsys.readouterr().out)
    assert code == 0 and out["status"] == "verified" and out["db_connection"] is False
    assert out["package"]["sha256"] == package.sha and out["package"]["records"] == 2
    assert out["approved_count"] == 2 and out["source_sha256"] == hashlib.sha256(package.source.read_bytes()).hexdigest()
    assert out["package"]["generator_code_matches_deployed"] is False                 # 합성 생성 정보


def test_package_dry_run_runs_without_pyproj_installed(tmp_path):
    """별도 프로세스에서 pyproj import를 막아도 패키지 검증은 성공하고 pyproj가 로드되지 않는다."""
    package = build(tmp_path)
    script = (
        "import sys, json\n"
        "class Block:\n"
        "    def find_spec(self, name, path=None, target=None):\n"
        "        if name == 'pyproj' or name.startswith('pyproj.'):\n"
        "            raise ImportError('pyproj blocked (test)')\n"
        "sys.meta_path.insert(0, Block())\n"
        "from database.scripts import import_seoul_restaurants as real\n"
        f"code = real.main({package_args(package, '--approve-package-sha256', package.sha)!r}, environ={{}})\n"
        "print('EXIT', code, 'PYPROJ_LOADED', 'pyproj' in sys.modules, file=sys.stderr)\n"
    )
    done = subprocess.run([sys.executable, "-c", script], cwd=REPO, capture_output=True, text=True,
                          encoding="utf-8", timeout=120, check=False)
    assert "EXIT 0 PYPROJ_LOADED False" in done.stderr, done.stderr
    assert json.loads(done.stdout)["status"] == "verified"


@pytest.mark.parametrize(("extra", "message"), [
    (["--source", "x.csv"], "exactly one of --source"),
    (["--target", "rehearsal"], "only for --target production"),
])
def test_package_option_conflicts_are_refused(tmp_path, capsys, extra, message):
    package = build(tmp_path)
    args = ["apply", "--initial-load", "--source-kind", GENERAL, "--package", str(package.path),
            "--manifest", str(package.manifest), *extra]
    if "--target" not in extra:
        args += ["--target", "production"]
    assert real.main(args, environ={}) == 2 and message in capsys.readouterr().err


def test_package_hash_option_needs_a_package(tmp_path, capsys):
    package = build(tmp_path)
    args = ["apply", "--target", "production", "--initial-load", "--source-kind", GENERAL, "--source",
            str(package.source), "--manifest", str(package.manifest), "--approve-package-sha256", package.sha]
    assert real.main(args, environ={}) == 2 and "needs --package" in capsys.readouterr().err


def test_package_execute_needs_the_package_hash_before_connecting(tmp_path, monkeypatch, capsys):
    package = build(tmp_path)
    monkeypatch.setattr(real, "connect_production", lambda *a, **k: pytest.fail("must not connect"))
    report = tmp_path / "report.json"
    code = real.main(package_args(package, "--execute", "--confirm-database", "playmate",
                                  "--approve-manifest-sha256", package.manifest_sha, "--report", str(report)),
                     environ={production.PASSWORD_ENV: "x"})
    assert code == 2 and "--approve-package-sha256" in capsys.readouterr().err
    assert json.loads(report.read_text(encoding="utf-8"))["status"] == "refused"


def test_package_execute_with_a_wrong_package_hash_is_refused_before_connecting(tmp_path, monkeypatch, capsys):
    package = build(tmp_path)
    no_source_parsing(monkeypatch)
    monkeypatch.setattr(real, "connect_production", lambda *a, **k: pytest.fail("must not connect"))
    code = real.main(package_args(package, "--execute", "--confirm-database", "playmate", "--report",
                                  str(tmp_path / "r.json"), "--approve-manifest-sha256", package.manifest_sha,
                                  "--approve-package-sha256", "0" * 64), environ={production.PASSWORD_ENV: "x"})
    assert code == 2 and "approved package hash" in capsys.readouterr().err


def test_build_package_cli_records_the_code_version(tmp_path, monkeypatch, capsys):
    pytest.importorskip("pyproj")
    source = write_source(tmp_path / "s.csv", rows())
    manifest, digest = write_manifest(tmp_path / "m.json", initial_document(source, GENERAL, [real_id(1)]))
    monkeypatch.setattr(real, "make_transformer", EastMetersTransformer)
    out_path = tmp_path / "p.json"
    code = real.main(["build-package", "--source-kind", GENERAL, "--source", str(source), "--manifest", str(manifest),
                      "--approve-manifest-sha256", digest, "--out", str(out_path)], environ={})
    out = json.loads(capsys.readouterr().out)
    assert code == 0 and out["status"] == "package_written" and out["records"] == 1
    assert out["package_sha256"] == hashlib.sha256(out_path.read_bytes()).hexdigest()
    generator = out["generator"]
    assert pkg.GIT_COMMIT.fullmatch(generator["git_commit"]) and isinstance(generator["git_dirty"], bool)
    assert generator["code_sha256"] == pkg.code_hashes() and generator["pyproj"] == prep.PROJ_VERSION
