"""12단계 정제 패키지 운영 경로: 최소 권한 적재 역할·운영 검사·INITIAL 트랜잭션·재실행·장애 분류를 실제 PostgreSQL로 검증한다.

운영 DB에는 접속하지 않는다. 일회용 DB(restaurant_080_rehearsal_test_<8 hex>, 071 적용)와 일회용 비슈퍼유저 적재 역할만
쓰고 지운다. 운영 연결 함수만 Python 수준에서 적재 역할의 테스트 연결로 바꾼다 (CLI 옵션 아님). 패키지는 합성 원본에서
로컬 생성 함수로 만든다. PLAYMATE_LOCAL_TEST_DB_URL(127.0.0.1:55432 관리 DB)이 있을 때만 실행한다.
"""

import json

import psycopg2
import pytest
from database.scripts import import_restaurants as legacy
from database.scripts import import_seoul_restaurants as real
from database.scripts import restaurant_import_core as core
from database.scripts import restaurant_import_production as production
from psycopg2 import sql

from tests.integration.test_postgres_restaurant_production_import_228 import (  # noqa: F401 (pytest fixtures)
    as_loader,
    loader,
    loader_connect,
)
from tests.integration.test_postgres_restaurant_production_outcome_228 import (
    CommitProxy,
)
from tests.integration.test_postgres_restaurant_real_import_228 import (  # noqa: F401 (pytest fixtures)
    db,
    one,
    rehearsal_url,
    run,
    state,
)
from tests.seoul_real_source import (
    GENERAL,
    REST,
    EastMetersTransformer,
    real_id,
    source_row,
)
from tests.test_restaurant_package_228 import (
    GENERATOR,
    build,
    no_source_parsing,
    rewrite,
    rows,
)

COLUMNS = ", ".join(core.COLUMNS)
LOST = psycopg2.OperationalError("server closed the connection unexpectedly (test)")


def counts(db):  # noqa: F811
    return one(db, "SELECT count(*) FROM public.restaurants"), one(db, "SELECT count(*) FROM public.restaurant_import_runs")


def stored(db, kind=GENERAL):  # noqa: F811
    return run(db, f"SELECT {COLUMNS} FROM public.restaurants WHERE source_kind = %s ORDER BY source_record_id",
               (kind,))


def clear(db):  # noqa: F811
    """일회용 DB의 맛집·이력만 비운다 (경로 교차 시험용, 관리자 연결)."""
    run(db, "DELETE FROM public.restaurants; DELETE FROM public.restaurant_import_runs")


def load(loader, package, *, approve=None, connect=None, preflight=False):  # noqa: F811
    options = {"confirm_database": "playmate", "environ": {}, "initial_load": True,
               "connect": connect or loader_connect(loader), "package_path": package.path,
               "approve_package_sha256": approve or package.sha}
    if preflight:
        return real.preflight_production(None, package.kind, package.manifest, **options)
    return real.apply_production(None, package.kind, package.manifest, approve_manifest_sha256=package.manifest_sha,
                                 **options)


def load_source(loader, package):  # noqa: F811
    """같은 원본·승인 파일을 원본 직접 파싱 경로로 적재 (교차 재실행 시험)."""
    return real.apply_production(package.source, package.kind, package.manifest,
                                 approve_manifest_sha256=package.manifest_sha, confirm_database="playmate",
                                 environ={}, transformer=EastMetersTransformer(), initial_load=True,
                                 connect=loader_connect(loader))


def cli(monkeypatch, loader, capsys, package, report, *, preflight=False, wrap=None):  # noqa: F811
    monkeypatch.setattr(real, "connect_production",
                        lambda environ, target: ((wrap or (lambda c: c))(as_loader(loader)), {"test": True}))
    args = ["apply", "--source-kind", package.kind, "--package", str(package.path), "--manifest",
            str(package.manifest), "--target", "production", "--initial-load", "--confirm-database", "playmate",
            "--report", str(report), "--approve-package-sha256", package.sha]
    args += ["--preflight"] if preflight else ["--execute", "--approve-manifest-sha256", package.manifest_sha]
    code = real.main(args, environ={production.PASSWORD_ENV: "not-used-by-the-test-connection"})
    out, err = capsys.readouterr()
    return code, (json.loads(out) if out.strip() else None), err


# ---------------------------------------------------------------------------------------------- 정상 적재
def test_package_load_stores_what_the_source_path_stores(db, loader, tmp_path, monkeypatch):  # noqa: F811
    package = build(tmp_path)
    load_source(loader, package)
    from_source = stored(db)
    source_run = run(db, "SELECT source_sha256, input_rows, source_collected_at, result_counts -> 'approval' "
                         "FROM public.restaurant_import_runs")
    clear(db)
    no_source_parsing(monkeypatch)                                  # 패키지 경로: 원본 파서·좌표 변환 없음
    outcome = load(loader, package)
    assert outcome["result"]["inserted"] == 2 and outcome["package"]["sha256"] == package.sha
    assert stored(db) == from_source                                # 적재 컬럼 전체가 원본 직접 경로와 같다
    assert run(db, "SELECT source_sha256, input_rows, source_collected_at, result_counts -> 'approval' "
                   "FROM public.restaurant_import_runs") == source_run
    recorded = one(db, "SELECT result_counts -> 'package' FROM public.restaurant_import_runs")
    assert recorded == {"sha256": package.sha, "format_version": 1, "generator": GENERATOR}
    assert one(db, "SELECT import_mode FROM public.restaurant_import_runs") == "INITIAL"
    assert run(db, "SELECT DISTINCT visibility, source_snapshot_at FROM public.restaurants") == [("VISIBLE", None)]


def test_two_sources_are_separate_package_loads(db, loader, tmp_path):  # noqa: F811
    general = build(tmp_path)
    rest = build(tmp_path, [source_row(1, kind=REST, business_type="커피숍")], (1,), kind=REST, name="rest")
    load(loader, general)
    load(loader, rest)
    assert run(db, "SELECT source_kind, count(*) FROM public.restaurants GROUP BY 1 ORDER BY 1") == [
        (GENERAL, 2), (REST, 1)]


# ---------------------------------------------------------------------------------------------- 운영 검사 유지
def test_connection_that_is_not_the_production_target_is_refused(db, loader, tmp_path):  # noqa: F811
    package = build(tmp_path)

    def connect(environ, target):
        return production.connect_production({production.PASSWORD_ENV: "x"}, target,
                                             driver_connect=lambda **_: as_loader(loader))
    with pytest.raises(legacy.ConnectedTargetRefused):
        load(loader, package, connect=connect)                      # 실제 연결 상대 127.0.0.1:55432 != 5432
    assert counts(db) == (0, 0)


def test_role_and_privilege_checks_still_apply(db, loader, tmp_path):  # noqa: F811
    package = build(tmp_path)
    run(db, sql.SQL("GRANT DELETE ON public.restaurants TO {}").format(sql.Identifier(loader["role"])))
    with pytest.raises(production.ProductionCheckFailed, match="public.restaurants"):
        load(loader, package)
    assert counts(db) == (0, 0)


def test_schema_mismatch_is_refused(db, loader, tmp_path):  # noqa: F811
    package = build(tmp_path)
    run(db, "ALTER TABLE public.restaurants DROP CONSTRAINT ck_restaurants_visible_distance")
    with pytest.raises(production.ProductionCheckFailed):
        load(loader, package)
    assert counts(db) == (0, 0)


# ---------------------------------------------------------------------------------------------- 재실행 정책
def test_same_package_replays_as_duplicate_file(db, loader, tmp_path):  # noqa: F811
    package = build(tmp_path)
    load(loader, package)
    before = state(db)
    assert load(loader, package)["result"] == {"duplicate_file": 1, "import_mode": "INITIAL"}
    assert state(db) == before
    assert load(loader, package, preflight=True)["readiness"].startswith("initial_already_recorded_matches")


def test_other_package_for_the_same_source_and_manifest_is_refused(db, loader, tmp_path):  # noqa: F811
    package = build(tmp_path)
    other = build(tmp_path, name="other", source=package.source, generator={**GENERATOR, "git_commit": "b" * 40})
    load(loader, package)
    before = state(db)
    other.manifest, other.manifest_sha = package.manifest, package.manifest_sha
    with pytest.raises(legacy.ImportAborted, match="different load path or refined package"):
        load(loader, other)
    assert load(loader, other, preflight=True)["readiness"].startswith("blocked")
    assert state(db) == before


def test_same_ids_with_changed_attributes_are_not_the_same_load(db, loader, tmp_path):  # noqa: F811
    package = build(tmp_path)
    load(loader, package)
    before = state(db)
    package.sha = rewrite(package, lambda d: d["records"][0].update(name="이름이 바뀐 가게"))
    with pytest.raises(legacy.ImportAborted, match="different load path or refined package"):
        load(loader, package)
    assert state(db) == before


def test_source_path_and_package_path_do_not_replay_each_other(db, loader, tmp_path):  # noqa: F811
    package = build(tmp_path)
    load_source(loader, package)
    with pytest.raises(legacy.ImportAborted, match="different load path"):
        load(loader, package)                                       # 원본 직접 적재 뒤 패키지
    assert load(loader, package, preflight=True)["readiness"].startswith("blocked")
    clear(db)
    load(loader, package)
    with pytest.raises(legacy.ImportAborted, match="different load path"):
        load_source(loader, package)                                # 패키지 적재 뒤 원본 직접
    assert counts(db) == (2, 1)


def test_other_manifest_after_a_package_load_is_refused(db, loader, tmp_path):  # noqa: F811
    package = build(tmp_path)
    load(loader, package)
    wider = build(tmp_path, approved=(1, 2, 8), name="wider", source=package.source)
    with pytest.raises(legacy.ImportAborted, match="already has 1 run"):
        load(loader, wider)
    assert counts(db) == (2, 1)


def test_history_that_no_longer_matches_the_rows_is_reported_not_replayed(db, loader, tmp_path):  # noqa: F811
    package = build(tmp_path)
    load(loader, package)
    run(db, "DELETE FROM public.restaurants WHERE source_record_id = %s", (real_id(2),))   # 외부 변경 가정
    assert load(loader, package, preflight=True)["readiness"].startswith("blocked")
    with pytest.raises(legacy.ImportAborted, match="differ from its approved IDs"):
        load(loader, package)
    assert counts(db) == (1, 1)                                     # 자동 복구·재적재 없음


# ---------------------------------------------------------------------------------------------- 장애·보고서
def test_partial_success_rolls_back_only_the_failed_source(db, loader, tmp_path, monkeypatch, capsys):  # noqa: F811
    general = build(tmp_path)
    rest = build(tmp_path, [source_row(1, kind=REST, business_type="커피숍")], (1,), kind=REST, name="rest")
    assert cli(monkeypatch, loader, capsys, general, tmp_path / "r1.json")[0] == 0
    after_general = state(db)

    def fail_before_commit(connection):
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1 / 0")
    code, out, _ = cli(monkeypatch, loader, capsys, rest, tmp_path / "r2.json",
                       wrap=lambda c: CommitProxy(c, before=fail_before_commit))
    assert code == 1 and out["status"] == "aborted" and out["db_error"]["sqlstate"] == "22012"
    assert state(db) == after_general                               # 일반음식점 유지, 휴게음식점 0건
    code, out, _ = cli(monkeypatch, loader, capsys, rest, tmp_path / "r3.json", preflight=True)
    assert code == 0 and out["readiness"] == "ready_for_initial_load"
    code, out, _ = cli(monkeypatch, loader, capsys, rest, tmp_path / "r4.json")
    assert code == 0 and out["result"]["inserted"] == 1 and out["package"]["sha256"] == rest.sha


def test_commit_unknown_with_a_package_recovers_by_preflight(db, loader, tmp_path, monkeypatch, capsys):  # noqa: F811
    package = build(tmp_path)
    code, out, _ = cli(monkeypatch, loader, capsys, package, tmp_path / "r1.json",
                       wrap=lambda c: CommitProxy(c, after_error=LOST))
    assert code == 4 and out["status"] == "commit_unknown" and counts(db) == (2, 1)
    code, out, _ = cli(monkeypatch, loader, capsys, package, tmp_path / "r2.json", preflight=True)
    assert code == 1 and out["readiness"].startswith("initial_already_recorded_matches")
    assert out["checks"]["source_state"]["recorded"][0]["package_sha256"] == package.sha
    code, out, _ = cli(monkeypatch, loader, capsys, package, tmp_path / "r3.json")
    assert code == 0 and out["status"] == "duplicate_file"


def test_report_failure_after_a_package_commit_is_exit_3(db, loader, tmp_path, monkeypatch, capsys):  # noqa: F811
    original, calls = real.ReportFile._fsync, iter(range(100))

    def fail_after_reservation(*args):
        if next(calls) >= 1:
            raise OSError(28, "No space left on device (test)")
        return original(*args)
    monkeypatch.setattr(real.ReportFile, "_fsync", staticmethod(fail_after_reservation))
    package = build(tmp_path)
    code, out, err = cli(monkeypatch, loader, capsys, package, tmp_path / "report.json")
    assert code == 3 and out["status"] == "applied"
    assert json.loads(err)["status"] == "committed_report_failed" and counts(db) == (2, 1)


def test_package_with_unapproved_rows_never_reaches_the_database(db, loader, tmp_path):  # noqa: F811
    package = build(tmp_path, approved=(1,), source_rows=rows())
    approve = rewrite(package, lambda d: d["records"].append({**d["records"][0], "source_record_id": real_id(8)}))
    with pytest.raises(real.ManifestError, match="not approved"):
        load(loader, package, approve=approve)
    assert counts(db) == (0, 0)
