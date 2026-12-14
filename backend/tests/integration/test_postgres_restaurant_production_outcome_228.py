"""10-1단계: 운영 적재 결과 분류(보고서·DB 오류·COMMIT 불명확)와 071 소유 역할을 실제 PostgreSQL로 검증한다.

운영 DB에는 접속하지 않는다. 일회용 DB(restaurant_080_rehearsal_test_<8 hex>)와 일회용 비슈퍼유저 역할만 쓰고 지운다.
CLI(main) 전체를 실행하되 운영 연결 함수만 Python 수준에서 적재 역할의 테스트 연결로 바꾼다 (CLI 옵션 아님).
COMMIT 응답 유실은 실제 COMMIT 뒤 드라이버 오류를 내거나, COMMIT을 보내지 않고 드라이버 오류를 내는 연결 래퍼로 만든다
(DB 상태는 실제 DB로 확인한다). PLAYMATE_LOCAL_TEST_DB_URL(127.0.0.1:55432 관리 DB)이 있을 때만 실행한다.
"""

import json
import secrets
from contextlib import closing
from urllib.parse import quote, urlsplit, urlunsplit

import psycopg2
import pytest
from psycopg2 import sql

from backend.app.core import schema_check
from database.scripts import import_restaurants as legacy
from database.scripts import import_seoul_restaurants as real
from database.scripts import restaurant_import_core as core
from database.scripts import restaurant_import_production as production
from tests.integration.test_postgres_restaurant_production_import_228 import (  # noqa: F401 (pytest fixtures)
    as_loader,
    loader,
)
from tests.integration.test_postgres_restaurant_real_import_228 import (  # noqa: F401 (pytest fixtures)
    MIGRATION,
    basic_rows,
    db,
    one,
    rehearsal_url,
    run,
    state,
)
from tests.local_test_db import require_local_test_db_url
from tests.seoul_real_source import (
    GENERAL,
    REST,
    EastMetersTransformer,
    initial_document,
    real_id,
    source_row,
    write_manifest,
    write_source,
)


class CommitProxy:
    """테스트 전용 연결 래퍼: commit()만 바꾼다. before는 COMMIT 전에 실행할 함수, after_error는 COMMIT 뒤 낼 오류."""

    def __init__(self, connection, *, send_commit=True, after_error=None, before=None):
        self._connection, self._send, self._after, self._before = connection, send_commit, after_error, before

    def __getattr__(self, name):
        return getattr(self._connection, name)

    def commit(self):
        if self._before:
            self._before(self._connection)
        if self._send:
            self._connection.commit()
        if self._after:
            raise self._after


@pytest.fixture
def cli(loader, tmp_path, monkeypatch):  # noqa: F811
    """main()으로 운영 --execute/--preflight를 실행한다. 반환: (exit, stdout JSON, stderr, 보고서 경로)."""
    monkeypatch.setattr(real, "make_transformer", EastMetersTransformer)
    counter = iter(range(1000))
    sources = {}

    def call(capsys, rows=None, approved=(1, 2), *, kind=GENERAL, wrap=None, report=None, preflight=False,
             source=None):
        step = next(counter)
        source = source or sources.get((kind, tuple(approved))) or write_source(
            tmp_path / f"source-{kind}-{step}.csv", rows or basic_rows())
        sources[(kind, tuple(approved))] = source
        manifest, digest = write_manifest(tmp_path / f"manifest-{kind}-{step}.json",
                                          initial_document(source, kind, [real_id(n, kind) for n in approved]))
        connection_wrap = wrap or (lambda connection: connection)
        monkeypatch.setattr(real, "connect_production",
                            lambda environ, target: (connection_wrap(as_loader(loader)), {"test": True}))
        report = report if report is not None else tmp_path / f"report-{step}.json"
        args = ["apply", "--source-kind", kind, "--source", str(source), "--manifest", str(manifest),
                "--target", "production", "--initial-load", "--confirm-database", "playmate", "--report", str(report)]
        args += ["--preflight"] if preflight else ["--execute", "--approve-manifest-sha256", digest]
        code = real.main(args, environ={production.PASSWORD_ENV: "not-used-by-the-test-connection"})
        out, err = capsys.readouterr()
        return code, (json.loads(out) if out.strip() else None), err, report
    return call


def counts(db):  # noqa: F811
    return one(db, "SELECT count(*) FROM public.restaurants"), one(db, "SELECT count(*) FROM public.restaurant_import_runs")


def report_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def no_secret(loader, *texts):  # noqa: F811
    password = urlsplit(loader["url"]).password
    return all(password not in text and "postgresql://" not in text for text in texts)


# ---------------------------------------------------------------------------------------------- 정상·보고서 사전 검증
def test_success_writes_the_final_report(db, cli, capsys):  # noqa: F811
    code, out, err, report = cli(capsys)
    assert code == 0 and out["status"] == "applied" and out["db_committed"] is True
    assert report_json(report) == out
    assert counts(db) == (2, 1)


def refuse_connect(monkeypatch):
    monkeypatch.setattr(real, "connect_production", lambda *a, **k: pytest.fail("must not connect"))


@pytest.mark.parametrize("case", ["exists", "missing_dir", "parent_is_file"])
def test_bad_report_path_is_refused_before_connecting(db, loader, tmp_path, monkeypatch, capsys, case):  # noqa: F811
    source = write_source(tmp_path / "s.csv", basic_rows())
    manifest, digest = write_manifest(tmp_path / "m.json", initial_document(source, GENERAL, [real_id(1)]))
    existing = tmp_path / "old-report.json"
    existing.write_text("old report", encoding="utf-8")
    (tmp_path / "file").write_text("x", encoding="utf-8")
    report = {"exists": existing, "missing_dir": tmp_path / "nope" / "r.json",
              "parent_is_file": tmp_path / "file" / "r.json"}[case]
    refuse_connect(monkeypatch)
    code = real.main(["apply", "--source-kind", GENERAL, "--source", str(source), "--manifest", str(manifest),
                      "--target", "production", "--execute", "--initial-load", "--confirm-database", "playmate",
                      "--approve-manifest-sha256", digest, "--report", str(report)],
                     environ={production.PASSWORD_ENV: "x"})
    assert code == 2 and "--report" in capsys.readouterr().err
    assert existing.read_text(encoding="utf-8") == "old report"                       # 덮어쓰지 않는다
    assert counts(db) == (0, 0)


def test_report_reservation_failure_is_refused_before_connecting(db, loader, tmp_path, monkeypatch, capsys):  # noqa: F811
    source = write_source(tmp_path / "s.csv", basic_rows())
    manifest, digest = write_manifest(tmp_path / "m.json", initial_document(source, GENERAL, [real_id(1)]))
    args = ["apply", "--source-kind", GENERAL, "--source", str(source), "--manifest", str(manifest),
            "--target", "production", "--execute", "--initial-load", "--confirm-database", "playmate",
            "--approve-manifest-sha256", digest]
    refuse_connect(monkeypatch)

    def denied(*args):
        raise PermissionError(13, "denied (test)")
    monkeypatch.setattr(real.ReportFile, "_open", staticmethod(denied))
    assert real.main([*args, "--report", str(tmp_path / "a.json")], environ={production.PASSWORD_ENV: "x"}) == 2
    assert not (tmp_path / "a.json").exists()
    monkeypatch.undo()
    refuse_connect(monkeypatch)
    monkeypatch.setattr(real.ReportFile, "_write", staticmethod(denied))
    assert real.main([*args, "--report", str(tmp_path / "b.json")], environ={production.PASSWORD_ENV: "x"}) == 2
    assert "cannot be written" in capsys.readouterr().err
    assert counts(db) == (0, 0)


# ---------------------------------------------------------------------------------------------- 커밋 후 보고서 실패
@pytest.mark.parametrize("hook", ["_write", "_fsync"])
def test_report_failure_after_commit_is_committed_report_failed(db, loader, cli, capsys, monkeypatch, hook):  # noqa: F811
    original = getattr(real.ReportFile, hook)
    calls = iter(range(100))

    def fail_after_reservation(*args):
        if next(calls) >= 1:                 # 1번째 호출 = 예약 표시, 그 뒤 = 최종 결과
            raise OSError(28, "No space left on device (test)")
        return original(*args)
    monkeypatch.setattr(real.ReportFile, hook, staticmethod(fail_after_reservation))
    code, out, err, report = cli(capsys)
    assert code == 3
    assert out["status"] == "applied"                                                 # stdout에는 실제 결과
    notice = json.loads(err)
    assert notice["status"] == "committed_report_failed" and notice["db_committed"] is True
    assert notice["db_outcome"] == "applied" and notice["outcome"]["result"]["inserted"] == 2
    assert counts(db) == (2, 1)                                                      # 데이터·이력 유지
    text = report.read_text(encoding="utf-8")
    if hook == "_write":
        assert text == ""                     # 최종 쓰기 실패: 빈 파일 (예약 표시도, 성공 결과도 아님)
    else:
        assert json.loads(text) == out        # fsync 실패: 내용은 실제 결과이나 디스크 반영 미확인 -> exit 3
    assert no_secret(loader, err, text)


def test_aborted_load_whose_report_also_fails_stays_aborted(db, loader, cli, capsys, monkeypatch):  # noqa: F811
    monkeypatch.setattr(core, "write_history", lambda *a, **k: (_ for _ in ()).throw(
        legacy.ImportAborted("history failed (test)")))
    original, calls = real.ReportFile._write, iter(range(100))

    def fail_final(*args):
        if next(calls) >= 1:
            raise OSError(28, "No space left on device (test)")
        return original(*args)
    monkeypatch.setattr(real.ReportFile, "_write", staticmethod(fail_final))
    code, out, err, _ = cli(capsys)
    assert code == 1 and out["status"] == "aborted" and out["db_committed"] is False
    assert json.loads(err)["status"] == "report_failed"
    assert counts(db) == (0, 0)


def test_closed_stdout_does_not_change_the_outcome(db, cli, capsys, monkeypatch):  # noqa: F811
    monkeypatch.setattr(real, "_print_quietly", lambda *a, **k: False)
    code, _, _, report = cli(capsys)
    assert code == 0 and report_json(report)["status"] == "applied" and counts(db) == (2, 1)


# ---------------------------------------------------------------------------------------------- DB 오류 분류
def test_driver_error_during_inserts_is_aborted_and_rolled_back(db, loader, cli, capsys, monkeypatch):  # noqa: F811
    original = core.write_initial_inserts

    def then_fail(cursor, inserts, batch_size):
        original(cursor, inserts, batch_size)
        cursor.execute("SELECT 1 / 0")                                               # 실제 서버 오류
    monkeypatch.setattr(core, "write_initial_inserts", then_fail)
    code, out, err, report = cli(capsys)
    assert code == 1 and out["status"] == "aborted" and out["phase"] == "write"
    assert out["db_error"]["sqlstate"] == "22012" and out["rollback_confirmed"] is True
    assert report_json(report)["status"] == "aborted" and counts(db) == (0, 0)
    assert no_secret(loader, json.dumps(out), err)


def test_history_insert_error_is_aborted(db, cli, capsys, monkeypatch):  # noqa: F811
    def bad_history(cursor, *args, **kwargs):
        cursor.execute("INSERT INTO public.restaurant_import_runs (source_kind) VALUES ('SEOUL_GENERAL')")
    monkeypatch.setattr(core, "write_history", bad_history)
    code, out, _, _ = cli(capsys)
    assert code == 1 and out["db_error"]["sqlstate"] == "23502" and counts(db) == (0, 0)


def test_commit_rejected_by_the_server_is_aborted(db, cli, capsys):  # noqa: F811
    """COMMIT 시점 오류에 서버 응답(SQLSTATE)이 있으면 커밋되지 않은 것이 확정이다 (지연 제약 트리거로 실제 재현)."""
    run(db, """
        CREATE FUNCTION public.reject_at_commit() RETURNS trigger LANGUAGE plpgsql AS
        $$ BEGIN RAISE EXCEPTION 'rejected at commit (test)'; END $$;
        CREATE CONSTRAINT TRIGGER reject_at_commit AFTER INSERT ON public.restaurant_import_runs
        DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION public.reject_at_commit();
    """)
    code, out, _, _ = cli(capsys)
    assert code == 1 and out["status"] == "aborted" and out["phase"] == "commit"
    assert out["db_error"]["sqlstate"] == "P0001" and counts(db) == (0, 0)


LOST = psycopg2.OperationalError("server closed the connection unexpectedly (test)")


def test_lost_commit_response_after_a_real_commit_is_commit_unknown_and_recovers(db, loader, cli, capsys):  # noqa: F811
    code, out, err, report = cli(capsys, wrap=lambda c: CommitProxy(c, after_error=LOST))
    assert code == 4 and out["status"] == "commit_unknown" and out["db_committed"] is None
    assert report_json(report)["status"] == "commit_unknown"
    assert counts(db) == (2, 1)                                   # 실제로는 커밋됨: 자동 삭제·재적재 없음
    before = state(db)
    code, out, _, _ = cli(capsys, preflight=True)                 # 복구 1: 읽기 전용 확인
    assert code == 1 and out["readiness"].startswith("initial_already_recorded_matches_this_manifest")
    recorded = out["checks"]["source_state"]["recorded"][0]
    assert recorded["manifest_sha256"] == out["manifest_sha256"] and recorded["inserted"] == 2
    assert out["checks"]["source_state"]["stored_ids_sha256"] == out["approved_ids_sha256"]
    code, out, _, _ = cli(capsys)                                 # 복구 2: 같은 승인 파일 재실행
    assert code == 0 and out["status"] == "duplicate_file" and state(db) == before
    assert no_secret(loader, err)


def test_commit_never_reaching_the_server_is_commit_unknown_and_retry_applies(db, cli, capsys):  # noqa: F811
    code, out, _, _ = cli(capsys, wrap=lambda c: CommitProxy(c, send_commit=False, after_error=LOST))
    assert code == 4 and out["status"] == "commit_unknown"
    assert counts(db) == (0, 0)                                   # 실제로는 커밋 안 됨 (세션 종료로 롤백)
    code, out, _, _ = cli(capsys, preflight=True)
    assert code == 0 and out["readiness"] == "ready_for_initial_load"
    code, out, _, _ = cli(capsys)
    assert code == 0 and out["status"] == "applied" and counts(db) == (2, 1)


def test_session_terminated_before_commit_is_not_reported_as_committed(db, loader, cli, capsys):  # noqa: F811
    """관리자가 COMMIT 직전 세션을 종료: 커밋되지 않았고 applied로 보고하지 않는다 (aborted 또는 commit_unknown)."""
    def kill(connection):
        pid = connection.get_backend_pid()
        run(db, "SELECT pg_terminate_backend(%s)", (pid,))
    code, out, _, _ = cli(capsys, wrap=lambda c: CommitProxy(c, before=kill))
    assert (code, out["status"]) in ((1, "aborted"), (4, "commit_unknown"))
    assert counts(db) == (0, 0)


# ---------------------------------------------------------------------------------------------- 부분 성공
def test_partial_success_retries_only_the_failed_source(db, cli, capsys, monkeypatch):  # noqa: F811
    assert cli(capsys)[0] == 0
    general = state(db)
    original = core.write_history
    monkeypatch.setattr(core, "write_history", lambda *a, **k: (_ for _ in ()).throw(
        legacy.ImportAborted("history failed (test)")))
    rest_rows = [source_row(1, kind=REST, business_type="커피숍"), source_row(2, kind=REST, business_type="커피숍")]
    code, out, _, _ = cli(capsys, rest_rows, (1,), kind=REST)
    assert code == 1 and out["status"] == "aborted"
    assert state(db) == general                                   # 성공한 일반음식점은 그대로
    monkeypatch.setattr(core, "write_history", original)
    code, out, _, _ = cli(capsys, rest_rows, (1,), kind=REST)
    assert code == 0 and out["result"]["inserted"] == 1
    assert run(db, "SELECT source_kind, count(*) FROM public.restaurants GROUP BY 1 ORDER BY 1") == [
        (GENERAL, 2), (REST, 1)]


# ---------------------------------------------------------------------------------------------- 071 소유 역할
@pytest.fixture
def owned_database():
    """기존 테이블 소유 역할(앱 역할)이 있는 새 일회용 DB. 071은 아직 적용하지 않는다."""
    base = require_local_test_db_url()
    name = f"restaurant_080_rehearsal_test_{secrets.token_hex(4)}"
    app = f"restaurant_app_test_{secrets.token_hex(4)}"
    password = secrets.token_urlsafe(18)
    with closing(legacy.connect_local_test_db(base)) as maintenance:
        maintenance.autocommit = True
        run(maintenance, sql.SQL("CREATE ROLE {} LOGIN PASSWORD {} NOSUPERUSER NOCREATEDB NOCREATEROLE").format(
            sql.Identifier(app), sql.Literal(password)))
        run(maintenance, sql.SQL("CREATE DATABASE {} OWNER {}").format(sql.Identifier(name), sql.Identifier(app)))
        try:
            target = urlsplit(base)
            admin_url = urlunsplit(target._replace(path=f"/{name}"))
            app_url = urlunsplit(target._replace(path=f"/{name}", netloc=(
                f"{quote(app)}:{quote(password, safe='')}@{target.hostname}:{target.port}")))
            with closing(legacy.connect_local_test_db(admin_url)) as admin:
                admin.autocommit = True
                run(admin, sql.SQL("SET ROLE {}").format(sql.Identifier(app)))          # 기존 테이블도 앱 역할 소유
                run(admin, "CREATE TABLE public.members (member_id BIGINT PRIMARY KEY); "
                           "INSERT INTO public.members VALUES (1), (2)")
                run(admin, "RESET ROLE")
                yield {"admin": admin, "app": app, "app_url": app_url}
        finally:
            run(maintenance, sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(name)))
            run(maintenance, sql.SQL("DROP ROLE IF EXISTS {}").format(sql.Identifier(app)))


def errors_071(url):
    with closing(legacy.connect_local_test_db(url)) as connection, connection.cursor() as cursor:
        return [issue.message for issue in schema_check.check_schema(cursor).errors if issue.step == "071"]


def test_071_applied_by_a_superuser_fails_the_app_role_strict_check(owned_database):
    run(owned_database["admin"], MIGRATION)                                          # 관리자 역할 그대로 적용
    assert errors_071(owned_database["app_url"]) == [
        f"{table} 테이블 없음(맛집 API 실패)" for table in schema_check.RESTAURANT_TABLES]


def test_071_applied_with_set_role_passes_the_app_role_check_and_api_privileges(owned_database):
    admin, app = owned_database["admin"], owned_database["app"]
    run(admin, sql.SQL("SET ROLE {}").format(sql.Identifier(app)))                    # 가이드 절차: 소유 역할로 적용
    run(admin, MIGRATION)
    run(admin, "RESET ROLE")
    assert run(admin, "SELECT DISTINCT tableowner FROM pg_tables WHERE schemaname = 'public' "
                      "AND tablename LIKE 'restaurant%'") == [(app,)]
    assert errors_071(owned_database["app_url"]) == []
    run(admin, """INSERT INTO public.restaurants (source_kind, source_record_id, category_code, name, latitude,
                      longitude, distance_m, walk_minutes, source_collected_at, visibility, business_status,
                      verification_result, source_status_code, source_detail_status_code)
                  VALUES ('SEOUL_GENERAL', '3000000-101-2020-00001', 'KOREAN', '가게', 37.48, 126.88, 10, 1,
                          '2026-10-01', 'VISIBLE', 'LICENSE_ACTIVE', 'LICENSE_DIRECT', '01', '01')""")
    with closing(legacy.connect_local_test_db(owned_database["app_url"])) as connection, connection, \
            connection.cursor() as cursor:                                            # 맛집 API·회원 탈퇴가 쓰는 작업
        cursor.execute("SELECT restaurant_id FROM public.restaurants FOR SHARE")
        restaurant = cursor.fetchone()[0]
        cursor.execute("INSERT INTO public.restaurant_reviews (restaurant_id, member_id, rating, content) "
                       "VALUES (%s, 1, 5, '맛있어요 정말') RETURNING review_id", (restaurant,))
        review = cursor.fetchone()[0]
        cursor.execute("UPDATE public.restaurant_reviews SET rating = 4 WHERE review_id = %s", (review,))
        cursor.execute("INSERT INTO public.restaurant_scraps (restaurant_id, member_id) VALUES (%s, 1), (%s, 2)",
                       (restaurant, restaurant))
        cursor.execute("DELETE FROM public.restaurant_scraps WHERE member_id = 2")      # 회원 탈퇴
        assert cursor.rowcount == 1
        cursor.execute("DELETE FROM public.restaurant_reviews WHERE review_id = %s", (review,))
    # 적재 역할 권한은 관리자가 따로 부여한다 (앱 소유 테이블에도 같은 SQL)
    loader_role = f"restaurant_loader_test_{secrets.token_hex(4)}"
    run(admin, sql.SQL("CREATE ROLE {} LOGIN PASSWORD 'x' NOSUPERUSER").format(sql.Identifier(loader_role)))
    try:
        database = run(admin, "SELECT current_database()")[0][0]
        for statement in production.loader_grants(loader_role, database):
            run(admin, statement)
        run(admin, sql.SQL("SET ROLE {}").format(sql.Identifier(loader_role)))
        assert run(admin, "SELECT has_column_privilege('public.restaurants', 'source_record_id', 'INSERT'), "
                          "has_table_privilege('public.restaurants', 'UPDATE')") == [(True, False)]
        run(admin, "RESET ROLE")
    finally:
        run(admin, "RESET ROLE")
        run(admin, sql.SQL("DROP OWNED BY {}").format(sql.Identifier(loader_role)))
        run(admin, sql.SQL("DROP ROLE {}").format(sql.Identifier(loader_role)))
