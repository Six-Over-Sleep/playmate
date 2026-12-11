"""9단계 운영 최초 적재 경로: CLI 거부 조건·고정 대상 정책·접속 후 대상 확인 (DB 없음, 가짜 연결만 사용)."""

import json

import psycopg2
import pytest

from database.scripts import import_restaurants as legacy
from database.scripts import import_seoul_restaurants as real
from database.scripts import restaurant_import_production as production
from tests.seoul_real_source import (
    GENERAL,
    EastMetersTransformer,
    initial_document,
    manifest_document,
    real_id,
    source_row,
    write_manifest,
    write_source,
)

ROOT = real.ROOT
PASSWORD = "loader-secret-value"
PRODUCTION_ENV = {production.PASSWORD_ENV: PASSWORD}


@pytest.fixture
def source(tmp_path):
    return write_source(tmp_path / "general.csv", [source_row(1), source_row(2), source_row(3, east_m=1200)])


@pytest.fixture
def initial_manifest(tmp_path, source):
    return write_manifest(tmp_path / "initial.json", initial_document(source, GENERAL, [real_id(1)]))


@pytest.fixture
def snapshot_manifest(tmp_path, source):
    return write_manifest(tmp_path / "snapshot.json", manifest_document(source, GENERAL, [real_id(1)]))


@pytest.fixture
def no_connect(monkeypatch):
    monkeypatch.setattr(real, "connect_production", lambda *a, **k: pytest.fail("must not connect"))
    monkeypatch.setattr(real, "connect_local_test_db", lambda *a, **k: pytest.fail("must not connect"))
    monkeypatch.setattr(real, "make_transformer", EastMetersTransformer)


@pytest.fixture
def no_io(no_connect, monkeypatch):
    monkeypatch.setattr(real, "read_source", lambda *a: pytest.fail("source must not be read"))


def production_args(source, manifest, *extra):
    return ["apply", "--source-kind", GENERAL, "--source", str(source), "--manifest", str(manifest),
            "--target", "production", *extra]


def execute_args(source, manifest, digest, report, *drop):
    options = {"--execute": [], "--initial-load": [], "--confirm-database": ["playmate"],
               "--approve-manifest-sha256": [digest], "--report": [str(report)]}
    flat = [item for key, value in options.items() if key not in drop for item in (key, *value)]
    return production_args(source, manifest, *flat)


# ---------------------------------------------------------------------------------------------- 접속 전 거부
@pytest.mark.parametrize(("drop", "message"), [
    (("--initial-load",), "accepts only an INITIAL manifest"),
    (("--confirm-database",), "--confirm-database"),
    (("--approve-manifest-sha256",), "--approve-manifest-sha256"),
    (("--report",), "--report"),
])
def test_production_execute_needs_every_flag_before_reading_input(tmp_path, no_io, capsys, drop, message):
    args = execute_args(tmp_path / "x.csv", tmp_path / "m.json", "a" * 64, tmp_path / "report.json", *drop)
    assert real.main(args, environ=PRODUCTION_ENV) == 2
    assert message in capsys.readouterr().err


def test_wrong_confirm_database_is_refused(tmp_path, no_io, capsys):
    args = execute_args(tmp_path / "x.csv", tmp_path / "m.json", "a" * 64, tmp_path / "report.json")
    args[args.index("playmate")] = "playmate_test"
    assert real.main(args, environ=PRODUCTION_ENV) == 2
    assert "--confirm-database must name the production database" in capsys.readouterr().err


@pytest.mark.parametrize("name", ["PGHOST", "PGHOSTADDR", "PGPORT", "PGDATABASE", "PGUSER", "PGPASSWORD",
                                  "PGSERVICE", "PGSERVICEFILE", "PGOPTIONS", "PGSSLMODE", "PGTARGETSESSIONATTRS"])
def test_libpq_environment_is_refused_before_reading_input(tmp_path, no_io, capsys, name):
    args = execute_args(tmp_path / "x.csv", tmp_path / "m.json", "a" * 64, tmp_path / "report.json")
    assert real.main(args, environ={**PRODUCTION_ENV, name: "db.example.com"}) == 2
    err = capsys.readouterr().err
    assert name in err and "db.example.com" not in err and PASSWORD not in err


def test_libpq_variables_in_the_real_process_environment_are_refused(monkeypatch):
    monkeypatch.setenv("PGHOSTADDR", "10.0.0.9")
    with pytest.raises(legacy.ApplyRefused, match="PGHOSTADDR"):
        production.production_params(PRODUCTION_ENV)


def test_snapshot_manifest_is_refused_for_production(tmp_path, source, snapshot_manifest, no_connect, capsys):
    manifest, digest = snapshot_manifest
    assert real.main(execute_args(source, manifest, digest, tmp_path / "report.json"), environ=PRODUCTION_ENV) == 2
    assert "needs --initial-load" in capsys.readouterr().err
    assert real.main(production_args(source, manifest, "--initial-load"), environ={}) == 2


def test_changed_manifest_is_refused_before_connecting(tmp_path, source, initial_manifest, no_connect, capsys):
    manifest, digest = initial_manifest
    manifest.write_bytes(manifest.read_bytes() + b" ")
    assert real.main(execute_args(source, manifest, digest, tmp_path / "report.json"), environ=PRODUCTION_ENV) == 2
    assert "manifest hash differs" in capsys.readouterr().err


def test_execute_and_preflight_cannot_be_combined(tmp_path, no_io, capsys):
    args = execute_args(tmp_path / "x.csv", tmp_path / "m.json", "a" * 64, tmp_path / "report.json")
    assert real.main([*args, "--preflight"], environ=PRODUCTION_ENV) == 2
    assert "cannot be combined" in capsys.readouterr().err


@pytest.mark.parametrize("extra", [["--preflight"], ["--confirm-database", "playmate"]])
def test_production_only_options_are_refused_for_the_rehearsal_target(tmp_path, no_io, capsys, extra):
    args = ["apply", "--source-kind", GENERAL, "--source", str(tmp_path / "x.csv"),
            "--manifest", str(tmp_path / "m.json"), *extra]
    assert real.main(args, environ={}) == 2
    assert "only for --target production" in capsys.readouterr().err


def test_production_report_must_stay_outside_the_repository(tmp_path, no_io, capsys):
    args = execute_args(tmp_path / "x.csv", tmp_path / "m.json", "a" * 64, ROOT / "production-report.json")
    assert real.main(args, environ=PRODUCTION_ENV) == 2
    assert "outside the repository" in capsys.readouterr().err
    assert not (ROOT / "production-report.json").exists()


def test_production_dry_run_is_db_free(tmp_path, source, initial_manifest, no_connect, capsys):
    manifest, digest = initial_manifest
    assert real.main(production_args(source, manifest, "--initial-load"), environ={}) == 0
    out = capsys.readouterr().out
    assert '"db_connection": false' in out and digest in out and '"target": "production"' in out


def test_cli_has_no_option_that_changes_the_production_target(capsys):
    with pytest.raises(SystemExit):
        real.main(["apply", "--help"])
    text = capsys.readouterr().out
    for option in ("--host", "--port", "--dsn", "--database-url", "--user", "--force", "--sslmode", "--snapshot"):
        assert option not in text
    assert "--confirm-database" in text and "--preflight" in text


def test_rehearsal_url_is_never_used_for_production(tmp_path, source, initial_manifest, no_connect, monkeypatch):
    manifest, digest = initial_manifest
    seen = []

    def fake_connect(environ, target):
        seen.append(production.production_params(environ, target, interactive=False))
        raise legacy.ApplyRefused("stop after building parameters")
    with pytest.raises(legacy.ApplyRefused, match="stop after"):
        real.apply_production(source, GENERAL, manifest, approve_manifest_sha256=digest, confirm_database="playmate",
                              environ={**PRODUCTION_ENV,
                                       "PLAYMATE_LOCAL_TEST_DB_URL": "postgresql://u:p@127.0.0.1:55432/x_test",
                                       "DB_HOST": "db.example.com", "DB_NAME": "other"},
                              transformer=EastMetersTransformer(), initial_load=True, connect=fake_connect)
    assert {key: seen[0][key] for key in ("host", "hostaddr", "port", "dbname", "user", "sslmode")} == {
        "host": "127.0.0.1", "hostaddr": "127.0.0.1", "port": "5432", "dbname": "playmate",
        "user": "playmate_restaurant_loader", "sslmode": "require"}


# ---------------------------------------------------------------------------------------------- 비밀번호
def test_missing_password_without_terminal_is_refused():
    with pytest.raises(legacy.ApplyRefused, match=production.PASSWORD_ENV):
        production.production_params({}, interactive=False)


def test_password_can_be_typed_when_the_environment_has_none():
    params = production.production_params({}, prompt=lambda text: "typed", interactive=True)
    assert params["password"] == "typed"


# ---------------------------------------------------------------------------------------------- 접속 후 대상 확인
class FakeCursor:
    def __init__(self, row):
        self.row = row

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, statement, params=None):
        pass

    def fetchone(self):
        return self.row


class FakeInfo:
    def __init__(self, ssl_in_use):
        self.ssl_in_use = ssl_in_use


class FakeConnection:
    def __init__(self, row, ssl_in_use=True):
        self.row, self.info, self.closed = row, FakeInfo(ssl_in_use), False

    def cursor(self):
        return FakeCursor(self.row)

    def rollback(self):
        pass

    def close(self):
        self.closed = True


GOOD_ROW = ("playmate", "playmate_restaurant_loader", "playmate_restaurant_loader", 5432, 180007, "18.7", True,
            "TLSv1.3")
GOOD_PEER = ("127.0.0.1", 5432)


def test_matching_connection_is_accepted_and_summary_has_no_secret():
    summary = production.verify_production_target(FakeConnection(GOOD_ROW), peer_of=lambda c: GOOD_PEER)
    assert summary == {"database": "playmate", "user": "playmate_restaurant_loader", "peer": "127.0.0.1:5432",
                       "server_port": 5432, "server_version": "18.7", "ssl": True, "ssl_version": "TLSv1.3"}


@pytest.mark.parametrize(("change", "peer", "ssl_in_use", "message"), [
    ({}, ("10.0.0.5", 5432), True, "연결 상대"),
    ({}, ("127.0.0.1", 55432), True, "연결 상대"),
    ({}, None, True, "연결 상대"),
    ({0: "playmate_test"}, GOOD_PEER, True, "DB 이름"),
    ({1: "playmate_app"}, GOOD_PEER, True, "적재 전용 역할"),
    ({2: "postgres"}, GOOD_PEER, True, "적재 전용 역할"),
    ({3: 55432}, GOOD_PEER, True, "서버 포트"),
    ({4: 170005}, GOOD_PEER, True, "주 버전"),
    ({6: False}, GOOD_PEER, True, "SSL"),
    ({6: None}, GOOD_PEER, True, "SSL"),
    ({}, GOOD_PEER, False, "SSL"),
])
def test_mismatching_connection_is_refused(change, peer, ssl_in_use, message):
    row = tuple(change.get(index, value) for index, value in enumerate(GOOD_ROW))
    with pytest.raises(legacy.ConnectedTargetRefused, match=message):
        production.verify_production_target(FakeConnection(row, ssl_in_use), peer_of=lambda c: peer)


def test_refused_connection_is_closed():
    connection = FakeConnection(GOOD_ROW[:1] + ("playmate_app",) + GOOD_ROW[2:])
    with pytest.raises(legacy.ConnectedTargetRefused):
        production.connect_production(PRODUCTION_ENV, driver_connect=lambda **params: connection,
                                      peer_of=lambda c: GOOD_PEER)
    assert connection.closed


def test_driver_errors_are_classified_without_connection_details():
    def fail(**params):
        raise RuntimeError(f'FATAL: password authentication failed for user "{params["user"]}" '
                           f'host {params["host"]} password {params["password"]}')
    with pytest.raises(legacy.ApplyRefused) as caught:
        production.connect_production(PRODUCTION_ENV, driver_connect=fail)
    text = str(caught.value)
    assert "인증 실패" in text and PASSWORD not in text and "127.0.0.1" not in text


def test_grant_sql_matches_the_guide():
    guide = (ROOT / "docs" / "RESTAURANT_IMPORT_GUIDE.md").read_text(encoding="utf-8")
    for statement in production.loader_grants():
        assert statement in guide
    for forbidden in ("GRANT DELETE", "GRANT UPDATE", "GRANT TRUNCATE", "GRANT ALL"):
        assert all(forbidden not in statement for statement in production.loader_grants())


# ---------------------------------------------------------------------------------------------- 보고서 예약·결과 분류
def test_report_is_reserved_exclusively_with_an_in_progress_placeholder(tmp_path):
    path = tmp_path / "report.json"
    report = real.ReportFile(path)
    placeholder = json.loads(path.read_text(encoding="utf-8"))
    assert placeholder["status"] == "in_progress" and placeholder["db_outcome"] == "unknown"
    assert report.finish('{"status": "applied"}\n') is None
    assert json.loads(path.read_text(encoding="utf-8")) == {"status": "applied"}
    with pytest.raises(legacy.ApplyRefused, match="already exists"):
        real.ReportFile(path)
    assert json.loads(path.read_text(encoding="utf-8")) == {"status": "applied"}      # 덮어쓰지 않는다


@pytest.mark.parametrize(("relative", "message"), [("missing/r.json", "does not exist"), ("file/r.json", "not a directory")])
def test_report_directory_must_exist(tmp_path, relative, message):
    (tmp_path / "file").write_text("x", encoding="utf-8")
    with pytest.raises(legacy.ApplyRefused, match=message):
        real.ReportFile(tmp_path / relative)


def test_report_inside_the_repository_is_refused():
    with pytest.raises(legacy.ApplyRefused, match="outside the repository"):
        real.ReportFile(ROOT / "production-report.json")
    assert not (ROOT / "production-report.json").exists()


class BrokenReport:
    path = "r.json"

    def finish(self, text):
        return "OSError"


@pytest.mark.parametrize(("result", "code", "expected_code", "status"), [
    ({"status": "applied", "db_committed": True}, 0, 3, "committed_report_failed"),
    ({"status": "duplicate_file", "db_committed": True}, 0, 3, "committed_report_failed"),
    ({"status": "aborted", "db_committed": False}, 1, 1, "report_failed"),
    ({"status": "commit_unknown", "db_committed": None}, 4, 4, "report_failed"),
    ({"status": "preflight_ok", "db_write": False}, 0, 2, "report_failed"),
])
def test_report_failure_never_changes_the_database_outcome(capsys, result, code, expected_code, status):
    assert real._finish_production(result, code, BrokenReport()) == expected_code
    out, err = capsys.readouterr()
    assert json.loads(out) == result
    notice = json.loads(err)
    assert notice["status"] == status and notice["db_outcome"] == result["status"]


def test_refusal_after_reservation_is_written_to_the_report(tmp_path, source, initial_manifest, no_connect, capsys):
    manifest, digest = initial_manifest
    report = tmp_path / "report.json"
    code = real.main(execute_args(source, manifest, "f" * 64, report), environ=PRODUCTION_ENV)
    assert code == 2
    written = json.loads(report.read_text(encoding="utf-8"))
    assert written["status"] == "refused" and written["db_write"] is False
    assert "manifest hash differs" in written["error"] and PASSWORD not in report.read_text(encoding="utf-8")


def test_driver_error_summary_has_no_connection_details():
    error = psycopg2.OperationalError(
        f'connection to server at "127.0.0.1", port 5432 failed: FATAL: password "{PASSWORD}" for user "loader"')
    summary = real.db_error(error)
    assert summary == {"class": "OperationalError", "sqlstate": None, "message": None}
    assert PASSWORD not in real.db_error_text(error) and "127.0.0.1" not in real.db_error_text(error)
