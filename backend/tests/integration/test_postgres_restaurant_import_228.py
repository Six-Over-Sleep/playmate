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
DAMAGED = "\udc82"        # CP949로 해독할 수 없는 바이트 (surrogateescape로 기록)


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
    # 같은 파일·같은 공급자 시각의 재처리 (수집 시각만 다름) → 음식점·이력 변경 없음
    assert apply(rows, snapshot=F1, collected_at=F4 + timedelta(days=1)) == {"duplicate_file": 1}
    assert histories(db) == 1
    assert apply(rows, snapshot=F2, marker="new file")["unchanged_rows"] == 1
    assert row_of(db, 1) == before
    assert one(db, "SELECT xmin::text FROM public.restaurants") == xmin
    assert histories(db) == 2


@pytest.mark.parametrize("snapshot", [F1, F2])
def test_old_and_equal_follow_up_refused_before_new_id(db, apply, snapshot):
    apply([fixture_row(1)], snapshot=F2)
    with pytest.raises(importer.ImportAborted, match="snapshot"):
        apply([fixture_row(2)], snapshot=snapshot)
    assert one(db, "SELECT count(*) FROM public.restaurants") == 1
    assert histories(db) == 1


def test_unknown_supplier_snapshot_is_refused_before_connection(db, apply, monkeypatch):
    # 정제·dry-run은 공급자 시각 미확인을 표현할 수 있지만, 파일 적용은 공급자 시각을 반드시 요구한다
    with monkeypatch.context() as patch:
        patch.setattr(importer, "connect_local_test_db", lambda _: pytest.fail("unexpected connection"))
        for kind in (GENERAL, REST):
            with pytest.raises(importer.ApplyRefused, match="supplier snapshot time is required"):
                apply([fixture_row(1)], snapshot=None, kind=kind)
    assert one(db, "SELECT count(*) FROM public.restaurants") == histories(db) == 0
    # 유효한 첫 스냅샷 → 더 최신 스냅샷 적용, 출처별 기준선은 독립
    assert apply([fixture_row(1)], snapshot=F2)["inserted"] == 1
    assert apply([fixture_row(2)], snapshot=F3)["inserted"] == 1
    assert apply([fixture_row(3)], snapshot=F1, kind=REST)["inserted"] == 1
    assert run(db, "SELECT source_kind, source_snapshot_at FROM public.restaurant_import_runs "
                   "ORDER BY source_kind, source_snapshot_at") == [(GENERAL, F2), (GENERAL, F3), (REST, F1)]


@pytest.mark.parametrize("legacy", [False, True])
def test_existing_unknown_snapshot_history_requires_operator_review(db, apply, legacy):
    # 스냅샷 시각 없는 이력(INITIAL, 또는 제약 없던 이전 071의 NULL 이력)은 임의 시각으로 고치거나 가장 오래된
    # 시각으로 보지 않고, 그 출처의 후속 적용을 거부한다
    if legacy:
        run(db, "ALTER TABLE public.restaurant_import_runs DROP CONSTRAINT ck_restaurant_import_runs_mode_snapshot")
    run(db, """INSERT INTO public.restaurant_import_runs
               (source_kind, source_sha256, import_mode, source_snapshot_at, source_collected_at, input_rows,
                result_counts)
               VALUES (%s, repeat('a', 64), %s, NULL, %s, 1, '{}')""",
        (GENERAL, "SNAPSHOT" if legacy else "INITIAL", F1))
    with pytest.raises(importer.ImportAborted, match="follow-up loads are blocked"):
        apply([fixture_row(1)], snapshot=F3)
    assert one(db, "SELECT count(*) FROM public.restaurants") == 0
    assert run(db, "SELECT source_snapshot_at FROM public.restaurant_import_runs") == [(None,)]
    assert apply([fixture_row(2)], snapshot=F3, kind=REST)["inserted"] == 1


def test_same_hash_replay_keeps_first_metadata_and_refuses_other_snapshot(db, scratch_url, tmp_path):
    source = source_file(tmp_path, [fixture_row(1)])

    def load(snapshot, collected, kind_source=source):
        return importer.apply_fixture(kind_source, collected_at=collected, snapshot_at=snapshot,
                                      publish_fixture=True, transformer=FixtureTransformer(),
                                      environ={ENV: scratch_url})

    assert load(F1, F4)["inserted"] == 1
    first = run(db, "SELECT * FROM public.restaurant_import_runs")
    # 같은 해시·같은 기준 시각: 수집 시각만 달라도 재처리이며 첫 이력은 그대로
    assert load(F1, F4 + timedelta(days=3)) == {"duplicate_file": 1}
    # 같은 해시·다른 기준 시각: 조용히 무시하지 않고 거부
    for snapshot in (F2, F1 - timedelta(days=1)):
        with pytest.raises(importer.ImportAborted, match="different supplier snapshot"):
            load(snapshot, F4)
    assert run(db, "SELECT * FROM public.restaurant_import_runs") == first
    # 다른 출처의 같은 해시는 독립 이력
    rest = source_file(tmp_path, [fixture_row(1)], REST)
    assert rest.sha256 == source.sha256
    assert load(F1, F4, rest)["inserted"] == 1
    assert histories(db) == 2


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


def test_stale_and_missing_versions_never_overwrite_and_unversioned_closure_only_hides(db, apply):
    apply([fixture_row(1, modified=T3), fixture_row(2, modified=T3), fixture_row(3, modified=T3)])
    first, second, third = row_of(db, 1), row_of(db, 2), row_of(db, 3)
    report = apply([fixture_row(1, modified=T2, status=("03", "02")),
                    fixture_row(2, modified=None, status=("03", "02"), closed="2026-10-05", name="Closed"),
                    fixture_row(3, modified=None, name="No version")], snapshot=F2)
    assert report["stale_rows"] == 1
    assert report["unknown_row_version"] == 2 and report["hidden_by_unversioned_closure"] == 1
    assert row_of(db, 1) == first and row_of(db, 3) == third
    # 날짜 없는 폐업(F6): 공개만 내리고 상태·버전·이름은 덮어쓰지 않는다
    closed = row_of(db, 2)
    assert closed["visibility"] == "HIDDEN"
    unchanged = {"visibility", "updated_at"}
    assert {k: v for k, v in closed.items() if k not in unchanged} == {
        k: v for k, v in second.items() if k not in unchanged}
    assert [(item["source_record_id"], item["reason"], item["action"]) for item in report["review"]] == [
        (key(2), "closure_without_version", "hidden"), (key(3), "unknown_row_version", "unchanged")]
    assert report["review"][0]["restaurant_id"] == second["restaurant_id"]
    # 이후 정상 자료로 확인돼도 자동 재공개하지 않는다
    apply([fixture_row(2, modified=T4)], snapshot=F3)
    assert row_of(db, 2)["visibility"] == "HIDDEN"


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
    # 수동 분류 기능이 없으므로 카테고리는 최신 업태로 자동 갱신된다 (수동 숨김은 유지)
    assert (current["name"], current["category_code"], current["visibility"]) == ("Refreshed", "KOREAN", "HIDDEN")
    assert run(db, "SELECT restaurant_id, rating FROM public.restaurant_reviews") == [(rid, 4)]
    assert run(db, "SELECT restaurant_id FROM public.restaurant_scraps") == [(rid,)]


def test_category_follows_latest_license_type(db, apply):
    apply([fixture_row(1), fixture_row(2)])
    first, second = row_of(db, 1), row_of(db, 2)
    # 한식 → 커피숍: 공개 유지, 카테고리 CAFE, 실질 정보 변경이므로 updated_at 갱신
    report = apply([fixture_row(1, modified=T2, business_type="\ucee4\ud53c\uc20d"),
                    fixture_row(2, modified=T2)], snapshot=F2)
    cafe = row_of(db, 1)
    assert (report["updated"], report["refreshed"]) == (1, 1)
    assert (cafe["category_code"], cafe["visibility"]) == ("CAFE", "VISIBLE")
    assert cafe["updated_at"] > first["updated_at"]
    # 업태가 같으면 카테고리도 같고 updated_at은 유지 (버전 메타데이터만 전진)
    assert (row_of(db, 2)["category_code"], row_of(db, 2)["updated_at"]) == ("KOREAN", second["updated_at"])
    # 부적합 업태 전환은 숨김, 다시 허용 업태가 돼도 자동 재공개 없음. GROUP_DINING은 자동 배정하지 않는다
    apply([fixture_row(1, modified=T3, business_type="\uae30\ud0c0")], snapshot=F3)
    assert (row_of(db, 1)["category_code"], row_of(db, 1)["visibility"]) == ("ETC", "HIDDEN")
    apply([fixture_row(1, modified=T4)], snapshot=F4)
    assert (row_of(db, 1)["category_code"], row_of(db, 1)["visibility"]) == ("KOREAN", "HIDDEN")
    assert one(db, "SELECT count(*) FROM public.restaurants WHERE category_code = 'GROUP_DINING'") == 0


def test_source_absence_and_relicense_do_not_merge_or_delete(db, apply):
    apply([fixture_row(1)])
    old = row_of(db, 1)
    assert apply([fixture_row(2, name="Fixture 1")], snapshot=F2)["missing_from_file"] == 1
    assert row_of(db, 1) == old
    assert row_of(db, 2)["restaurant_id"] != old["restaurant_id"]


def damaged(n, **kwargs):
    """관리 필드(사업장명)가 CP949 해독 손상으로 격리되는 행."""
    return fixture_row(n, name=DAMAGED, **kwargs)


CLOSED = {"status": ("03", "02")}
# 기존 DB 행은 모두 T3 정상·공개. (같은 파일의 행들, 기대 공개 상태, 검수 사유, 조치, 정상 행 적용 여부)
QUARANTINE_CASES = {
    "older_damaged": ([damaged(1, modified=T1)], "VISIBLE", "stale_quarantine", "unchanged", False),
    "older_damaged_closure": ([damaged(1, modified=T1, **CLOSED)], "VISIBLE", "stale_quarantine", "unchanged", False),
    "equal_damaged_no_closure": ([damaged(1, modified=T3)], "VISIBLE", "same_version_quarantine", "unchanged",
                                 False),
    "equal_valid_conflict": ([fixture_row(1, modified=T3), fixture_row(1, modified=T3, name="Other")],
                             "VISIBLE", "same_version_quarantine", "unchanged", False),
    "older_valid_conflict": ([fixture_row(1, modified=T1), fixture_row(1, modified=T1, name="Other")],
                             "VISIBLE", "stale_quarantine", "unchanged", False),
    "newer_damaged": ([damaged(1, modified=T4)], "HIDDEN", "newer_quarantine", "hidden", False),
    "newer_closed_bad_date": ([fixture_row(1, modified=T4, closed="2026-13-45", **CLOSED)], "HIDDEN",
                              "newer_quarantine", "hidden", False),
    "unknown_version_closure": ([damaged(1, modified=None, **CLOSED)], "HIDDEN", "closure_without_version",
                                "hidden", False),
    "unreadable_version_closure": ([fixture_row(1, modified=T4, **CLOSED)[:8] + [DAMAGED, "", "1", "1"]],
                                   "HIDDEN", "closure_without_version", "hidden", False),
    "unknown_version_no_closure": ([damaged(1, modified=None)], "VISIBLE", "unknown_version_quarantine",
                                   "unchanged", False),
    "newest_valid_with_older_damaged": ([fixture_row(1, modified=T4, name="Newest"), damaged(1, modified=T2)],
                                        "VISIBLE", None, None, True),
    "older_valid_with_newer_damaged": ([fixture_row(1, modified=T2, name="Older"), damaged(1, modified=T4)],
                                       "HIDDEN", "newer_quarantine", "hidden", False),
    "equal_valid_and_damaged": ([fixture_row(1, modified=T4, name="Same"), damaged(1, modified=T4)],
                                "HIDDEN", "newer_quarantine", "hidden", False),
    "valid_with_unknown_damaged": ([fixture_row(1, modified=T4, name="Valid"), damaged(1, modified=None)],
                                   "HIDDEN", "newer_quarantine", "hidden", False),
}


@pytest.mark.parametrize("order", ["forward", "reversed"])
@pytest.mark.parametrize("case", list(QUARANTINE_CASES))
def test_quarantine_follows_row_version_and_never_copies_values(db, apply, case, order):
    rows, visibility, reason, action, applies_valid = QUARANTINE_CASES[case]
    apply([fixture_row(1, modified=T3), fixture_row(2, modified=T3)])
    before = row_of(db, 1)
    rid = before["restaurant_id"]
    run(db, "INSERT INTO public.restaurant_reviews (restaurant_id, member_id, rating, content) VALUES (%s,1,4,'ok')",
        (rid,))
    run(db, "INSERT INTO public.restaurant_scraps (restaurant_id, member_id) VALUES (%s,2)", (rid,))
    ordered = rows if order == "forward" else list(reversed(rows))
    report = apply([*ordered, fixture_row(2, modified=T3)], snapshot=F2)
    after = row_of(db, 1)
    assert after["visibility"] == visibility
    if applies_valid:
        assert report["superseded_quarantine_rows"] == 1 and "quarantined_keys" in report
        assert (after["name"], after["source_modified_at"]) == ("Newest", T4)
    else:
        # 격리 값과 버전은 저장 필드에 들어가지 않는다 (공개 상태·updated_at만 바뀔 수 있다)
        ignored = {"visibility", "updated_at"}
        assert {k: v for k, v in after.items() if k not in ignored} == {
            k: v for k, v in before.items() if k not in ignored}
        if visibility == "VISIBLE":
            assert after == before
        review = [item for item in report["review"] if item["source_record_id"] == key(1)]
        assert review == [{"restaurant_id": rid, "source_record_id": key(1), "reason": reason, "action": action}]
        stored = one(db, "SELECT result_counts FROM public.restaurant_import_runs WHERE source_snapshot_at = %s",
                     (F2,))
        assert stored["review"] == report["review"]
    assert row_of(db, 2)["visibility"] == "VISIBLE"
    assert run(db, "SELECT restaurant_id FROM public.restaurant_reviews") == [(rid,)]
    assert run(db, "SELECT restaurant_id FROM public.restaurant_scraps") == [(rid,)]
    # 격리·검수로 숨긴 뒤 더 최신 정상 파일이 와도 자동 재공개하지 않는다
    apply([fixture_row(1, modified=T4 + timedelta(days=1)), fixture_row(2, modified=T3)], snapshot=F3)
    assert row_of(db, 1)["visibility"] == visibility


def test_equal_version_closure_evidence_conflict_rejects_whole_file(db, apply):
    # 같은 수정 시각에 판독 가능한 폐업 근거가 기존 정상 상태와 충돌하면 어느 쪽도 확정하지 않고 파일 전체를 거부한다
    apply([fixture_row(1, modified=T3), fixture_row(2, modified=T3)])
    before = run(db, "SELECT * FROM public.restaurants ORDER BY restaurant_id")
    for rows in ([damaged(1, modified=T3, **CLOSED)],
                 [fixture_row(1, modified=T3), fixture_row(1, modified=T3, **CLOSED)]):
        with pytest.raises(importer.ImportAborted, match="closure evidence"):
            apply([*rows, fixture_row(2, modified=T4)], snapshot=F2)
    assert run(db, "SELECT * FROM public.restaurants ORDER BY restaurant_id") == before
    assert histories(db) == 1


def test_quarantine_keeps_manual_hidden_and_reports_unstored_keys(db, apply):
    apply([fixture_row(1, modified=T3)])
    run(db, "UPDATE public.restaurants SET visibility = 'HIDDEN'")
    before = row_of(db, 1)
    report = apply([damaged(1, modified=T4), damaged(9, modified=T4)], snapshot=F2)
    assert row_of(db, 1) == before
    assert "hidden_by_quarantine" not in report
    assert (report["quarantined_keys"], report["quarantined_keys_not_stored"]) == (2, 1)
    assert [(item["reason"], item["action"]) for item in report["review"]] == [("newer_quarantine", "already_hidden")]
    assert one(db, "SELECT count(*) FROM public.restaurants") == 1


def test_real_pyproj_epsg5174_fixture_reaches_postgres(db, scratch_url, tmp_path):
    # FixtureTransformer 대신 실제 pyproj(EPSG:5174 → WGS84)로 작은 가상 CSV를 변환해 적재까지 확인한다
    pytest.importorskip("pyproj")
    x, y = 189863.137, 440684.861        # 교육장 기준점의 EPSG:5174 좌표
    rows = [fixture_row(1, x=f"{x}", y=f"{y}"), fixture_row(2, x=f"{x}", y=f"{y + 950}"),
            fixture_row(3, x=f"{x}", y=f"{y + 1050}"), fixture_row(4, x=f"{y}", y=f"{x}")]
    source = source_file(tmp_path, rows)
    report = importer.apply_fixture(source, collected_at=F4, snapshot_at=F1, publish_fixture=True,
                                    environ={ENV: scratch_url})
    assert (report["inserted"], report["ineligible_new"]) == (2, 2)
    center, near = row_of(db, 1), row_of(db, 2)
    assert center["distance_m"] == 0 and center["walk_minutes"] == 1
    assert abs(center["latitude"] - prep.CENTER[0]) < 1e-5 and abs(center["longitude"] - prep.CENTER[1]) < 1e-5
    assert 945 <= near["distance_m"] <= 958 and near["walk_minutes"] == -(-near["distance_m"] // 67)
    assert near["latitude"] > center["latitude"]          # Y(북쪽) 증가 → 위도 증가 (축 순서 확인)
    assert one(db, "SELECT count(*) FROM public.restaurants WHERE source_record_id IN (%s, %s)",
               (key(3), key(4))) == 0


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
    assert apply(rows, snapshot=F1) == {"duplicate_file": 1}
    replay_time = time.perf_counter() - start
    start = time.perf_counter()
    assert apply([fixture_row(i, modified=T2, name=f"Updated {i}") for i in range(size)],
                 snapshot=F2)["updated"] == size
    updated_time = time.perf_counter() - start
    print(f"fixture timings: {size=} first={inserted_time:.3f}s replay={replay_time:.3f}s update={updated_time:.3f}s")
    assert one(db, "SELECT count(*) FROM public.restaurants") == size
    assert one(db, "SELECT sum(input_rows) FROM public.restaurant_import_runs") == size * 2
