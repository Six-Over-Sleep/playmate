"""Repeatable Seoul fixture imports on dedicated PostgreSQL databases."""

import csv
import re
import secrets
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
from threading import Event
from urllib.parse import urlsplit, urlunsplit

import pytest
from psycopg2 import errors, sql
from psycopg2.extras import RealDictCursor

from app.repositories.restaurant_repository import lock_public_restaurant
from backend.app.core.schema_check import _has_restaurant_import_keys
from database.scripts import import_restaurants as legacy
from database.scripts import import_seoul_restaurant_fixtures as importer
from database.scripts import prepare_restaurants as prep
from tests.local_test_db import require_local_test_db_url

ROOT = Path(__file__).resolve().parents[3]
MIGRATION = (ROOT / "database/sql/071_restaurants.sql").read_text(encoding="utf-8")
T1 = datetime(2026, 10, 1, 10)
T2 = T1 + timedelta(days=1)
T3 = T2 + timedelta(days=1)
T4 = T3 + timedelta(days=1)
F1 = T1 + timedelta(days=10)
F2 = F1 + timedelta(days=1)
F3 = F2 + timedelta(days=1)
F4 = F3 + timedelta(days=1)
ENV = "PLAYMATE_LOCAL_TEST_DB_URL"
GENERAL, REST = prep.SOURCE_KINDS


@pytest.fixture
def scratch_url():
    base = require_local_test_db_url()
    params = legacy.local_connection_params(legacy.require_local_test_db_url({ENV: base}))
    maintenance_name = params["dbname"] == "playmate_test" or re.fullmatch(
        r"restaurant_074_regression_test_[0-9a-f]{8}", params["dbname"],
    )
    if (params["hostaddr"], params["port"]) != ("127.0.0.1", "55432") or not maintenance_name:
        pytest.fail("expected the dedicated loopback test container maintenance database")
    name = f"restaurant_073_test_{secrets.token_hex(4)}"
    with closing(legacy.connect_local_test_db(base)) as admin:
        admin.autocommit = True
        run(admin, sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
        try:
            url = urlunsplit(urlsplit(base)._replace(path=f"/{name}"))
            with closing(legacy.connect_local_test_db(url)) as setup:
                with setup:
                    run(setup, """
                        CREATE TABLE public.members (member_id BIGINT PRIMARY KEY);
                        INSERT INTO public.members VALUES (1), (2);
                    """)
                    run(setup, MIGRATION)
            yield url
        finally:
            run(admin, sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name)))


@pytest.fixture
def db(scratch_url):
    with closing(legacy.connect_local_test_db(scratch_url)) as connection:
        connection.autocommit = True
        yield connection


def run(connection, command, params=None):
    with connection.cursor() as cursor:
        cursor.execute(command, params)
        return cursor.fetchall() if cursor.description else None


def one(connection, command, params=None):
    return run(connection, command, params)[0][0]


def key(n):
    return f"PM-SEOUL-FIXTURE-{n:010d}"


def fixture_row(n, *, name=None, modified=T1, status=("01", "01"), closed="", x="1", y="1",
                address="Fixture road", business_type="\ud55c\uc2dd"):
    return [
        key(n), name or f"Fixture {n}", address, "", business_type, *status, closed,
        modified.isoformat(sep=" ") if modified else "", "", x, y,
    ]


def source_file(tmp_path, rows, kind=GENERAL, *, marker=""):
    path = tmp_path / "source.csv"
    with path.open("w", encoding="cp949", errors="surrogateescape", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow((*prep.FIELDS, "fixture_marker"))
        for row in rows:
            writer.writerow((*row, marker))
    return prep.read_source(path, kind)


class FixtureTransformer:
    def transform(self, x, y):
        distance_offset = 0 if x == 1 else 0.02
        return prep.CENTER[1] + distance_offset, prep.CENTER[0]


@pytest.fixture
def apply(scratch_url, tmp_path):
    def load(rows, *, snapshot=F1, kind=GENERAL, marker="", publish=True, batch_size=500,
             collected_at=F4, environ=None):
        source = source_file(tmp_path, rows, kind, marker=marker)
        return importer.apply_fixture(
            source, collected_at=collected_at, snapshot_at=snapshot, publish_fixture=publish,
            batch_size=batch_size, transformer=FixtureTransformer(), environ=environ or {ENV: scratch_url},
        )
    return load


def row_of(connection, n, kind=GENERAL):
    with connection.cursor(cursor_factory=RealDictCursor) as cursor:
        cursor.execute("SELECT * FROM public.restaurants WHERE source_kind = %s AND source_record_id = %s",
                       (kind, key(n)))
        return dict(cursor.fetchone())


def histories(db):
    return one(db, "SELECT count(*) FROM public.restaurant_import_runs")


def test_first_load_limits_scope_and_keeps_source_namespaces(db, apply):
    result = apply([fixture_row(1), fixture_row(2, x="2"), fixture_row(3, status=("03", "02")),
                    fixture_row(4, business_type="\ud3b8\uc758\uc810"),
                    fixture_row(5, business_type="\uae30\ud0c0")])
    assert (result["inserted"], result["ineligible_new"]) == (1, 4)
    apply([fixture_row(1)], kind=REST)
    assert row_of(db, 1)["restaurant_id"] != row_of(db, 1, REST)["restaurant_id"]
    assert row_of(db, 1)["visibility"] == "VISIBLE"
    assert histories(db) == 2


def test_fixture_visibility_is_off_by_default(db, scratch_url, tmp_path):
    source = source_file(tmp_path, [fixture_row(1)])
    importer.apply_fixture(source, collected_at=F1, snapshot_at=F1, transformer=FixtureTransformer(),
                           environ={ENV: scratch_url})
    assert row_of(db, 1)["visibility"] == "HIDDEN"


def test_strict_import_keys_and_071_detect_incomplete_history(db):
    with db.cursor() as cursor:
        assert _has_restaurant_import_keys(cursor)
    run(db, "ALTER TABLE public.restaurant_import_runs DROP CONSTRAINT uq_restaurant_import_runs_snapshot")
    with db.cursor() as cursor:
        assert not _has_restaurant_import_keys(cursor)
    with pytest.raises(errors.RaiseException, match="uq_restaurant_import_runs_snapshot"):
        run(db, MIGRATION)
    run(db, "ROLLBACK")


def test_same_file_and_equal_version_replay(db, apply):
    rows = [fixture_row(1)]
    apply(rows)
    before = row_of(db, 1)
    xmin = one(db, "SELECT xmin::text FROM public.restaurants")
    assert apply(rows, snapshot=F2) == {"duplicate_file": 1}
    assert histories(db) == 1
    assert apply(rows, snapshot=F2, marker="new file")["unchanged_rows"] == 1
    assert row_of(db, 1) == before
    assert one(db, "SELECT xmin::text FROM public.restaurants") == xmin
    assert histories(db) == 2


@pytest.mark.parametrize("snapshot", [F1, F2, None])
def test_old_equal_and_unknown_follow_up_refused_before_new_id(db, apply, snapshot):
    apply([fixture_row(1)], snapshot=F2)
    with pytest.raises(importer.ImportAborted, match="snapshot"):
        apply([fixture_row(2)], snapshot=snapshot)
    assert one(db, "SELECT count(*) FROM public.restaurants") == 1
    assert histories(db) == 1


def test_unknown_first_source_is_hidden_and_cannot_be_ordered_automatically(db, apply):
    apply([fixture_row(1)], snapshot=None)
    assert row_of(db, 1)["source_snapshot_at"] is None
    assert row_of(db, 1)["visibility"] == "HIDDEN"
    with pytest.raises(importer.ImportAborted, match="unknown"):
        apply([fixture_row(2)], snapshot=F2)
    assert histories(db) == 1


def test_metadata_refresh_prevents_t1_t3_t2_regression(db, apply):
    apply([fixture_row(1)])
    first = row_of(db, 1)
    report = apply([fixture_row(1, modified=T3)], snapshot=F2, collected_at=F4 + timedelta(days=1))
    refreshed = row_of(db, 1)
    assert report["refreshed"] == 1
    assert refreshed["updated_at"] == first["updated_at"]
    assert refreshed["source_modified_at"] == T3
    assert refreshed["source_collected_at"] > first["source_collected_at"]
    assert apply([fixture_row(1, modified=T2, name="Out of order")], snapshot=F3)["stale_rows"] == 1
    assert row_of(db, 1) == refreshed


def test_stale_and_missing_versions_cannot_hide_or_overwrite(db, apply):
    apply([fixture_row(1, modified=T3), fixture_row(2, modified=T3)])
    first, second = row_of(db, 1), row_of(db, 2)
    report = apply([fixture_row(1, modified=T2, status=("03", "02")),
                    fixture_row(2, modified=None, status=("03", "02"))], snapshot=F2)
    assert report["stale_rows"] == report["unknown_row_version"] == 1
    assert row_of(db, 1) == first and row_of(db, 2) == second


def test_equal_row_version_conflict_rejects_whole_file(db, apply):
    apply([fixture_row(2)])
    original = row_of(db, 2)
    with pytest.raises(importer.ImportAborted, match="same row version"):
        apply([fixture_row(1), fixture_row(2, name="Changed")], snapshot=F2)
    assert row_of(db, 2) == original
    assert one(db, "SELECT count(*) FROM public.restaurants") == histories(db) == 1


@pytest.mark.parametrize("x", ["", "2"])
def test_closed_missing_or_outside_coordinates_are_applied(db, apply, x):
    apply([fixture_row(1)])
    first = row_of(db, 1)
    report = apply([fixture_row(1, modified=T2, status=("03", "02"), x=x, address="")], snapshot=F2)
    closed = row_of(db, 1)
    assert report["hidden_by_closure"] == 1
    assert (closed["business_status"], closed["visibility"]) == ("CLOSED", "HIDDEN")
    assert closed["road_address"] == first["road_address"]
    if x:
        assert closed["distance_m"] > 1000
    else:
        assert all(closed[column] == first[column] for column in importer.LOCATION)
    apply([fixture_row(1, modified=T3)], snapshot=F3)
    assert (row_of(db, 1)["business_status"], row_of(db, 1)["visibility"]) == ("LICENSE_ACTIVE", "HIDDEN")


@pytest.mark.parametrize("change", [
    {"x": "2"}, {"x": ""}, {"x": "NaN"}, {"business_type": "\ud3b8\uc758\uc810"},
    {"business_type": "\ud638\ud504/\ud1b5\ub2ed"}, {"status": ("99", "99")},
])
def test_latest_ineligible_policy_hides_and_recovery_stays_hidden(db, apply, change):
    apply([fixture_row(1)])
    first = row_of(db, 1)
    assert apply([fixture_row(1, modified=T2, **change)], snapshot=F2)["hidden_by_policy"] == 1
    hidden = row_of(db, 1)
    assert hidden["visibility"] == "HIDDEN"
    if change.get("x") in {"", "NaN"}:
        assert all(hidden[column] == first[column] for column in importer.LOCATION)
    if change.get("x") == "2":
        assert hidden["distance_m"] > 1000
    if "status" in change:
        assert hidden["business_status"] == "UNVERIFIED"
    apply([fixture_row(1, modified=T3)], snapshot=F3)
    assert row_of(db, 1)["visibility"] == "HIDDEN"


def test_update_preserves_local_fields_identity_relationships_and_hidden_state(db, apply):
    apply([fixture_row(1)])
    first = row_of(db, 1)
    rid = first["restaurant_id"]
    run(db, """UPDATE public.restaurants SET price_range = 'price', recommended_menu = 'menu',
               business_hours = 'hours', category_code = 'GROUP_DINING', visibility = 'HIDDEN'""")
    run(db, "INSERT INTO public.restaurant_reviews (restaurant_id, member_id, rating, content) VALUES (%s,1,4,'ok')",
        (rid,))
    run(db, "INSERT INTO public.restaurant_scraps (restaurant_id, member_id) VALUES (%s,2)", (rid,))
    apply([fixture_row(1, modified=T2, name="Refreshed")], snapshot=F2)
    current = row_of(db, 1)
    assert (current["restaurant_id"], current["created_at"]) == (rid, first["created_at"])
    assert (current["price_range"], current["recommended_menu"], current["business_hours"]) == ("price", "menu", "hours")
    assert (current["name"], current["category_code"], current["visibility"]) == ("Refreshed", "GROUP_DINING", "HIDDEN")
    assert run(db, "SELECT restaurant_id, rating FROM public.restaurant_reviews") == [(rid, 4)]
    assert run(db, "SELECT restaurant_id FROM public.restaurant_scraps") == [(rid,)]


def test_source_absence_and_relicense_do_not_merge_or_delete(db, apply):
    apply([fixture_row(1)])
    old = row_of(db, 1)
    assert apply([fixture_row(2, name="Fixture 1")], snapshot=F2)["missing_from_file"] == 1
    assert row_of(db, 1) == old
    assert row_of(db, 2)["restaurant_id"] != old["restaurant_id"]


@pytest.mark.parametrize("invalid", ["bad_version", "conflicting_version"])
def test_quarantine_hides_matched_key_without_copying_values(db, apply, invalid):
    apply([fixture_row(1), fixture_row(2)])
    before = row_of(db, 1)
    bad = fixture_row(1, modified=T2, name="Corrupt")
    rows = [bad, fixture_row(2)]
    if invalid == "bad_version":
        bad[8] = "invalid"
    else:
        rows.append(fixture_row(1, modified=T2))
    result = apply(rows, snapshot=F2)
    assert result["hidden_by_quarantine"] == result["quarantined_keys"] == 1
    after = row_of(db, 1)
    assert after["visibility"] == "HIDDEN"
    assert {k: v for k, v in after.items() if k not in {"visibility", "updated_at"}} == {
        k: v for k, v in before.items() if k not in {"visibility", "updated_at"}
    }
    assert row_of(db, 2)["visibility"] == "VISIBLE"


@pytest.mark.parametrize(("target", "failure"), [("host", "%2Clocalhost"), ("hostaddr", "10.0.0.1"),
                                                  ("port", "5432"), ("dbname", "playmate_test")])
def test_unsafe_dsn_is_refused_without_writes(db, apply, target, failure):
    host = "127.0.0.1" + failure if target == "host" else "localhost"
    port = failure if target == "port" else "55432"
    dbname = failure if target == "dbname" else "restaurant_073_test_12345678"
    query = f"?hostaddr={failure}" if target == "hostaddr" else ""
    with pytest.raises(importer.ApplyRefused):
        apply([fixture_row(1)], environ={ENV: f"postgresql://user@{host}:{port}/{dbname}{query}"})
    assert histories(db) == 0


def test_libpq_environment_cannot_redirect_fixture_apply(db, apply, monkeypatch):
    monkeypatch.setenv("PGHOSTADDR", "192.0.2.100")
    monkeypatch.setenv("PGHOST", "example.invalid")
    monkeypatch.setenv("PGDATABASE", "other")
    monkeypatch.setenv("PGPORT", "1")
    assert apply([fixture_row(1)])["inserted"] == 1


@pytest.mark.parametrize("variable", ["PGSERVICE", "PGSERVICEFILE"])
def test_actual_service_environment_is_refused(db, apply, monkeypatch, variable):
    monkeypatch.setenv(variable, "test-service")
    with pytest.raises(importer.ApplyRefused):
        apply([fixture_row(1)])
    assert histories(db) == 0


@pytest.mark.parametrize("bad_key", ["3170000-101-2026-00001", "\udc82"])
def test_real_or_unidentified_key_refused_before_connection(tmp_path, monkeypatch, bad_key):
    row = fixture_row(1)
    row[0] = bad_key
    source = source_file(tmp_path, [row, fixture_row(2)])
    monkeypatch.setattr(importer, "connect_local_test_db", lambda _: pytest.fail("unexpected connection"))
    with pytest.raises(importer.ApplyRefused):
        importer.apply_fixture(source, collected_at=F1, snapshot_at=F1)


def test_missing_collection_time_refused_before_connection(tmp_path, monkeypatch):
    source = source_file(tmp_path, [fixture_row(1)])
    monkeypatch.setattr(importer, "connect_local_test_db", lambda _: pytest.fail("unexpected connection"))
    for invalid in (None, F1.replace(tzinfo=timezone.utc)):
        with pytest.raises(importer.ApplyRefused):
            importer.apply_fixture(source, collected_at=invalid, snapshot_at=F1)


@pytest.mark.parametrize("failure", ["insert", "update", "history"])
def test_late_database_error_rolls_back_batches_closure_and_history(db, apply, failure):
    apply([fixture_row(1), fixture_row(2), fixture_row(3)])
    before = run(db, "SELECT * FROM public.restaurants ORDER BY restaurant_id")
    # A CHECK fires after earlier statements have completed; the history failure also follows closure.
    if failure == "history":
        run(db, "ALTER TABLE public.restaurant_import_runs ADD CHECK (input_rows < 6)")
    else:
        run(db, "ALTER TABLE public.restaurants ADD CHECK (name <> 'Fail late')")
    rows = [fixture_row(1, modified=T2, status=("03", "02"), x=""), fixture_row(2, modified=T2),
            fixture_row(3, modified=T2, name="Fail late" if failure == "update" else "Changed"),
            fixture_row(4), fixture_row(5), fixture_row(6, name="Fail late" if failure == "insert" else "Last")]
    with pytest.raises(errors.CheckViolation):
        apply(rows, snapshot=F2, batch_size=1)
    assert run(db, "SELECT * FROM public.restaurants ORDER BY restaurant_id") == before
    assert histories(db) == 1
    # A later execution on the same snapshot can acquire the advisory lock and commit.
    assert apply([fixture_row(1, modified=T2, status=("03", "02"))], snapshot=F2)["hidden_by_closure"] == 1


def wait_for_blocking_pid(db, blocker_pid, query_fragment):
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        if one(db, """
            SELECT EXISTS (SELECT 1 FROM pg_stat_activity
                           WHERE %s = ANY(pg_blocking_pids(pid)) AND query LIKE %s)
        """, (blocker_pid, f"%{query_fragment}%")):
            return
        time.sleep(0.01)
    pytest.fail("expected PostgreSQL lock wait was not observed")


def test_advisory_lock_and_api_row_lock_interaction(db, apply, scratch_url):
    apply([fixture_row(1)])
    rid = row_of(db, 1)["restaurant_id"]
    with closing(legacy.connect_local_test_db(scratch_url)) as reader:
        with reader.cursor() as cursor:
            assert lock_public_restaurant(cursor, rid)
        with ThreadPoolExecutor(max_workers=1) as executor:
            future = executor.submit(apply, [fixture_row(1, modified=T2, status=("03", "02"))], snapshot=F2)
            try:
                wait_for_blocking_pid(db, reader.get_backend_pid(), "FOR UPDATE")
                assert histories(db) == 1
                with pytest.raises(importer.ImportAborted, match="advisory lock"):
                    apply([fixture_row(2)], snapshot=F3)
            finally:
                reader.rollback()
            assert future.result(timeout=5)["hidden_by_closure"] == 1
    with db.cursor() as cursor:
        assert not lock_public_restaurant(cursor, rid)
    assert apply([fixture_row(2)], snapshot=F3)["inserted"] == 1


def test_api_share_lock_waits_and_rechecks_after_closure(db, apply, scratch_url, monkeypatch):
    apply([fixture_row(1)])
    rid = row_of(db, 1)["restaurant_id"]
    before_commit, allow_commit = Event(), Event()
    original = importer._apply_transaction
    writer_pids = []

    def pause_after_writes(cursor, *args, **kwargs):
        result = original(cursor, *args, **kwargs)
        writer_pids.append(cursor.connection.get_backend_pid())
        before_commit.set()
        if not allow_commit.wait(10):
            pytest.fail("test did not release import transaction")
        return result

    def api_lock():
        with closing(legacy.connect_local_test_db(scratch_url)) as connection, connection.cursor() as cursor:
            return lock_public_restaurant(cursor, rid)

    monkeypatch.setattr(importer, "_apply_transaction", pause_after_writes)
    with ThreadPoolExecutor(max_workers=2) as executor:
        writer = executor.submit(apply, [fixture_row(1, modified=T2, status=("03", "02"))], snapshot=F2)
        try:
            assert before_commit.wait(5)
            reader = executor.submit(api_lock)
            wait_for_blocking_pid(db, writer_pids[0], "FOR SHARE")
        finally:
            allow_commit.set()
        assert writer.result(timeout=5)["hidden_by_closure"] == 1
        assert not reader.result(timeout=5)


def test_bulk_fixture_replay_and_update(db, apply):
    size = 10_000
    rows = [fixture_row(i) for i in range(size)]
    start = time.perf_counter()
    assert apply(rows)["inserted"] == size
    inserted_time = time.perf_counter() - start
    start = time.perf_counter()
    assert apply(rows, snapshot=F2) == {"duplicate_file": 1}
    replay_time = time.perf_counter() - start
    start = time.perf_counter()
    assert apply([fixture_row(i, modified=T2, name=f"Updated {i}") for i in range(size)],
                 snapshot=F2)["updated"] == size
    updated_time = time.perf_counter() - start
    print(f"fixture timings: {size=} first={inserted_time:.3f}s replay={replay_time:.3f}s update={updated_time:.3f}s")
    assert one(db, "SELECT count(*) FROM public.restaurants") == size
    assert one(db, "SELECT sum(input_rows) FROM public.restaurant_import_runs") == size * 2
