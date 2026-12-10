"""8단계 실제 원본 적재 경로: 합성 원본·합성 승인 자료로 리허설 PostgreSQL DB에서 검증한다.

PLAYMATE_LOCAL_TEST_DB_URL(127.0.0.1:55432의 관리 DB)이 있을 때만 실행한다. 테스트마다
restaurant_080_rehearsal_test_<8 hex> DB를 만들어 071을 적용하고 끝나면 지운다. 실제 원본·운영 DB는 쓰지 않는다.
"""

import json
import re
import secrets
from contextlib import closing
from datetime import timedelta
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

import pytest
from psycopg2 import sql
from psycopg2.extras import RealDictCursor

from database.scripts import import_restaurants as legacy
from database.scripts import import_seoul_restaurant_fixtures as fixtures
from database.scripts import import_seoul_restaurants as real
from database.scripts import prepare_restaurants as prep
from database.scripts import restaurant_import_core as core
from tests.local_test_db import require_local_test_db_url
from tests.seoul_real_source import (
    CAFE,
    COLLECTED,
    CONVENIENCE,
    GENERAL,
    OTHER,
    REST,
    SNAPSHOT,
    T1,
    EastMetersTransformer,
    later,
    manifest_document,
    real_id,
    source_row,
    write_manifest,
    write_source,
)

ROOT = Path(__file__).resolve().parents[3]
MIGRATION = (ROOT / "database/sql/071_restaurants.sql").read_text(encoding="utf-8")
ENV = "PLAYMATE_LOCAL_TEST_DB_URL"


@pytest.fixture
def rehearsal_url():
    base = require_local_test_db_url()
    params = legacy.local_connection_params(legacy.require_local_test_db_url({ENV: base}))
    maintenance = params["dbname"] == "playmate_test" or re.fullmatch(
        r"restaurant_074_regression_test_[0-9a-f]{8}", params["dbname"])
    if (params["hostaddr"], params["port"]) != ("127.0.0.1", "55432") or not maintenance:
        pytest.fail("expected the dedicated loopback test container maintenance database")
    name = f"restaurant_080_rehearsal_test_{secrets.token_hex(4)}"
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
def db(rehearsal_url):
    with closing(legacy.connect_local_test_db(rehearsal_url)) as connection:
        connection.autocommit = True
        yield connection


def run(connection, command, params=None):
    with connection.cursor() as cursor:
        cursor.execute(command, params)
        return cursor.fetchall() if cursor.description else None


def one(connection, command, params=None):
    return run(connection, command, params)[0][0]


def restaurant(db, n, kind=GENERAL):
    with db.cursor(cursor_factory=RealDictCursor) as cursor:
        cursor.execute("SELECT * FROM public.restaurants WHERE source_kind = %s AND source_record_id = %s",
                       (kind, real_id(n, kind)))
        found = cursor.fetchone()
        return dict(found) if found else None


def state(db):
    """음식점·이력·후기·스크랩 전체 스냅샷 (롤백·재처리 비교용)."""
    return (
        run(db, "SELECT * FROM public.restaurants ORDER BY restaurant_id"),
        run(db, "SELECT source_kind, source_sha256, result_counts FROM public.restaurant_import_runs ORDER BY 1, 2"),
        run(db, "SELECT review_id, restaurant_id, member_id FROM public.restaurant_reviews ORDER BY 1"),
        run(db, "SELECT restaurant_id, member_id FROM public.restaurant_scraps ORDER BY 1, 2"),
    )


@pytest.fixture
def load(rehearsal_url, tmp_path):
    counter = iter(range(1000))

    def apply(rows, approved, *, kind=GENERAL, times=None, approve_hash=None, document_change=None, url=None,
              transformer=None):
        step = next(counter)
        source = write_source(tmp_path / f"source-{step}.csv", rows)
        document = manifest_document(source, kind, approved, **(times or {}))
        if document_change:
            document_change(document)
        manifest, digest = write_manifest(tmp_path / f"manifest-{step}.json", document)
        return real.apply_reviewed(
            source, kind, manifest, approve_manifest_sha256=approve_hash or digest,
            environ={ENV: url or rehearsal_url}, transformer=transformer or EastMetersTransformer())
    return apply


def basic_rows():
    return [
        source_row(1), source_row(2, business_type=CAFE, east_m=900), source_row(3, east_m=1200),
        source_row(4, business_type=CONVENIENCE), source_row(5, business_type=OTHER),
        source_row(6, status=("03", "02"), closed="2026-09-01"), source_row(7, modified=None),
        source_row(8),
    ]


# ---------------------------------------------------------------------------------------------- 최초 적재
def test_only_approved_candidates_are_registered_and_published(db, load):
    result = load(basic_rows(), [real_id(1), real_id(2)])
    assert (result["inserted"], result["unapproved_new"], result["ineligible_new"]) == (2, 1, 5)
    assert (result["approved_keys"], result["approved_already_stored"]) == (2, 0)
    stored = run(db, "SELECT source_record_id, visibility, category_code, distance_m FROM public.restaurants "
                     "ORDER BY source_record_id")
    assert stored == [(real_id(1), "VISIBLE", "KOREAN", 10), (real_id(2), "VISIBLE", "CAFE", 900)]
    assert restaurant(db, 8) is None                                 # 승인 안 된 자동 후보는 등록하지 않는다
    row = restaurant(db, 1)
    assert (row["source_snapshot_at"], row["source_collected_at"], row["price_range"]) == (SNAPSHOT, COLLECTED, None)
    history = run(db, "SELECT source_snapshot_at, source_collected_at, input_rows, result_counts "
                      "FROM public.restaurant_import_runs")
    assert len(history) == 1
    snapshot, collected, input_rows, counts = history[0]
    assert (snapshot, collected, input_rows) == (SNAPSHOT, COLLECTED, 8)
    approval = counts["approval"]
    assert (approval["dataset_id"], approval["approved_count"], approval["approved_by"]) == (
        "OA-16094", 2, "테스트 검수자")
    assert re.fullmatch(r"[0-9a-f]{64}", approval["manifest_sha256"])
    assert "가상식당" not in json.dumps(counts, ensure_ascii=False)       # 이력에는 행 내용이 없다


BAD_MANIFESTS = {
    "unknown_id": ([real_id(99)], None, "not_in_source"),
    "other_kind_id": ([real_id(1, REST)], None, "not_in_source"),
    "outside_radius": ([real_id(3)], None, "outside_1km"),
    "excluded_type": ([real_id(4)], None, "business_type_excluded"),
    "review_type": ([real_id(5)], None, "business_type_review"),
    "closed": ([real_id(6)], None, "not_active_license"),
    "duplicate_id": ([real_id(1), real_id(1)], None, "duplicate approved IDs"),
    "snapshot_missing": ([real_id(1)], lambda d: d["supplier_snapshot"].update(at=None), "supplier_snapshot.at"),
    "basis_missing": ([real_id(1)], lambda d: d["supplier_snapshot"].update(basis_reference=" "), "basis_reference"),
    "basis_download": ([real_id(1)], lambda d: d["supplier_snapshot"].update(basis_type="DOWNLOAD_TIME"),
                       "basis_type"),
    "approver_missing": ([real_id(1)], lambda d: d["review"].pop("approved_by"), "review must have"),
    "wrong_dataset": ([real_id(1)], lambda d: d["source"].update(dataset_id="OA-16095"), "dataset_id"),
    "wrong_kind": ([real_id(1)], lambda d: d["source"].update(**real.DATASETS[REST], source_kind=REST),
                   "source_kind does not match"),
    "sha_mismatch": ([real_id(1)], lambda d: d["source"].update(file_sha256="0" * 64), "hash, size or row count"),
    "rows_mismatch": ([real_id(1)], lambda d: d["source"].update(input_rows=7), "hash, size or row count"),
}


@pytest.mark.parametrize("case", sorted(BAD_MANIFESTS))
def test_invalid_approval_is_refused_before_connecting(db, load, monkeypatch, case):
    approved, change, message = BAD_MANIFESTS[case]
    before = state(db)
    monkeypatch.setattr(real, "connect_local_test_db", lambda *a: pytest.fail("refused input must not connect"))
    with pytest.raises(real.ApplyRefused, match=message):
        load(basic_rows(), approved, document_change=change)
    assert state(db) == before and one(db, "SELECT count(*) FROM public.restaurants") == 0


def test_manifest_hash_must_match_the_users_approval(db, load, monkeypatch):
    monkeypatch.setattr(real, "connect_local_test_db", lambda *a: pytest.fail("must not connect"))
    with pytest.raises(real.ManifestError, match="differs from the approved hash"):
        load(basic_rows(), [real_id(1)], approve_hash="f" * 64)
    assert one(db, "SELECT count(*) FROM public.restaurant_import_runs") == 0


def test_fixture_and_rehearsal_targets_stay_separate(db, rehearsal_url, tmp_path, load):
    fixture_source = tmp_path / "fixture.csv"
    row = source_row(1)
    row[0] = "PM-SEOUL-FIXTURE-0000000001"
    write_source(fixture_source, [row])
    with pytest.raises(fixtures.ApplyRefused, match="7-3 test database"):
        fixtures.apply_fixture(prep.read_source(fixture_source, GENERAL), collected_at=COLLECTED, snapshot_at=SNAPSHOT,
                               transformer=EastMetersTransformer(), environ={ENV: rehearsal_url})
    fixture_db = urlunsplit(urlsplit(rehearsal_url)._replace(path="/restaurant_073_test_0123abcd"))
    with pytest.raises(real.ApplyRefused, match="rehearsal database"):
        load(basic_rows(), [real_id(1)], url=fixture_db)
    assert one(db, "SELECT count(*) FROM public.restaurants") == 0


def test_real_pyproj_epsg5174_source_reaches_rehearsal_db(db, load):
    x, y = 189863.137, 440684.861                    # 교육장 기준점의 EPSG:5174 좌표 (7-6 검증과 같은 값)
    rows = [source_row(1, xy=(f"{x}", f"{y}")), source_row(2, xy=(f"{x}", f"{y + 950}")),
            source_row(3, xy=(f"{x}", f"{y + 1050}")), source_row(4, xy=(f"{y}", f"{x}"))]
    with pytest.raises(real.ManifestError, match="outside_1km|no_valid_coordinates"):
        load(rows, [real_id(1), real_id(3)], transformer=prep.make_transformer())
    result = load(rows, [real_id(1), real_id(2)], transformer=prep.make_transformer())
    assert (result["inserted"], result["ineligible_new"]) == (2, 2)
    stored = dict(run(db, "SELECT source_record_id, distance_m FROM public.restaurants WHERE visibility = 'VISIBLE'"))
    assert stored[real_id(1)] <= 1 and 940 <= stored[real_id(2)] <= 960


# ---------------------------------------------------------------------------------------------- 반복·최신성
def test_same_file_replay_is_idempotent_and_bound_to_its_manifest(db, load, tmp_path):
    rows = basic_rows()
    load(rows, [real_id(1), real_id(2)])
    before = state(db)
    assert load(rows, [real_id(1), real_id(2)]) == {"duplicate_file": 1}      # 같은 원본·같은 승인 내용
    assert state(db) == before
    with pytest.raises(core.ImportAborted, match="different approval manifest"):
        load(rows, [real_id(1)])                                              # 같은 원본을 다른 승인으로 재사용
    with pytest.raises(core.ImportAborted, match="different supplier snapshot"):
        load(rows, [real_id(1), real_id(2)], times=later(1))
    assert state(db) == before


def test_older_supplier_snapshot_is_refused(db, load):
    load(basic_rows(), [real_id(1)], times=later(10))
    before = state(db)
    older = [*basic_rows(), source_row(9)]
    with pytest.raises(core.ImportAborted, match="older or conflicting supplier snapshot"):
        load(older, [real_id(9)])
    assert state(db) == before


# ---------------------------------------------------------------------------------------------- 기존 음식점 갱신
def test_stored_restaurants_follow_freshness_policy_without_approval(db, load):
    load(basic_rows(), [real_id(1), real_id(2)])
    first, second = restaurant(db, 1), restaurant(db, 2)
    run(db, "UPDATE public.restaurants SET price_range = '9,000원', recommended_menu = '국밥' "
            "WHERE restaurant_id = %s", (first["restaurant_id"],))
    run(db, "INSERT INTO public.restaurant_reviews (restaurant_id, member_id, rating, content) "
            "VALUES (%s, 1, 5, '맛있어요')", (first["restaurant_id"],))
    run(db, "INSERT INTO public.restaurant_scraps (restaurant_id, member_id) VALUES (%s, 2), (%s, 2)",
        (first["restaurant_id"], second["restaurant_id"]))
    newer = T1 + timedelta(days=5)
    follow_up = [
        source_row(1, modified=newer, status=("03", "02"), closed="2026-10-05", east_m=None),   # 폐업, 좌표 없음
        source_row(2, business_type=CAFE, modified=newer, east_m=1300),                        # 반경 이탈
        source_row(9),                                                                          # 새 후보, 미승인
    ]
    result = load(follow_up, [], times=later(10))
    assert (result["hidden_by_closure"], result["hidden_by_policy"], result["unapproved_new"]) == (1, 1, 1)
    assert sorted((item["source_record_id"], item["reason"], item["action"]) for item in result["review"]) == [
        (real_id(1), "closure", "hidden"), (real_id(2), "policy", "hidden")]
    assert {item["restaurant_id"] for item in result["review"]} == {first["restaurant_id"], second["restaurant_id"]}
    closed, moved = restaurant(db, 1), restaurant(db, 2)
    assert (closed["visibility"], closed["business_status"]) == ("HIDDEN", "CLOSED")
    assert (closed["latitude"], closed["longitude"], closed["road_address"]) == (
        first["latitude"], first["longitude"], first["road_address"])            # 마지막 유효 좌표·주소 보존
    assert (closed["price_range"], closed["recommended_menu"]) == ("9,000원", "국밥")
    assert (moved["visibility"], moved["distance_m"]) == ("HIDDEN", 1300)
    assert restaurant(db, 9) is None
    assert one(db, "SELECT count(*) FROM public.restaurant_reviews WHERE restaurant_id = %s",
               (first["restaurant_id"],)) == 1
    assert one(db, "SELECT count(*) FROM public.restaurant_scraps") == 2
    # 승인 목록에 다시 넣어도 이미 등록된 음식점을 자동 재공개하지 않는다
    reopened = [source_row(1, modified=newer + timedelta(days=1))]
    result = load(reopened, [real_id(1)], times=later(20))
    assert (result["approved_already_stored"], result.get("inserted", 0)) == (1, 0)
    assert restaurant(db, 1)["visibility"] == "HIDDEN"
    assert restaurant(db, 1)["restaurant_id"] == first["restaurant_id"]


def test_missing_rows_are_not_deleted_and_stale_rows_do_not_overwrite(db, load):
    load(basic_rows(), [real_id(1), real_id(2)])
    first = restaurant(db, 1)
    result = load([source_row(1, name="오래된 이름", modified=T1 - timedelta(days=1))], [], times=later(10))
    assert (result["stale_rows"], result["missing_from_file"]) == (1, 1)
    assert restaurant(db, 1) == first and restaurant(db, 2)["visibility"] == "VISIBLE"


# ---------------------------------------------------------------------------------------------- 실패·원자성
def test_failure_after_writes_rolls_back_restaurants_and_history(db, load, monkeypatch):
    load(basic_rows(), [real_id(1), real_id(2)])
    before = state(db)

    def fail_after_writes(*args, **kwargs):
        assert one(db, "SELECT count(*) FROM public.restaurant_import_runs") == 1
        raise RuntimeError("simulated failure after restaurant writes")

    monkeypatch.setattr(core, "write_hides", fail_after_writes)
    follow_up = [source_row(1, name="바뀐 이름", modified=T1 + timedelta(days=5)), source_row(8)]
    with pytest.raises(RuntimeError, match="simulated failure"):
        load(follow_up, [real_id(8)], times=later(10))
    assert state(db) == before


def test_conflicting_rows_abort_with_a_key_report(db, rehearsal_url, tmp_path, monkeypatch, capsys):
    rows = basic_rows()
    source = write_source(tmp_path / "first.csv", rows)
    manifest, digest = write_manifest(tmp_path / "first.json", manifest_document(source, GENERAL, [real_id(1)]))
    monkeypatch.setattr(real, "make_transformer", EastMetersTransformer)
    args = ["apply", "--source-kind", GENERAL, "--execute"]
    assert real.main([*args, "--source", str(source), "--manifest", str(manifest),
                      "--approve-manifest-sha256", digest], environ={ENV: rehearsal_url}) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "applied"
    before = state(db)
    conflict = [source_row(1, name="같은 시각 다른 이름")]                       # 같은 최종수정일자, 다른 내용
    source = write_source(tmp_path / "second.csv", conflict)
    manifest, digest = write_manifest(tmp_path / "second.json",
                                      manifest_document(source, GENERAL, [], **later(10)))
    report = tmp_path / "report.json"
    code = real.main([*args, "--source", str(source), "--manifest", str(manifest), "--approve-manifest-sha256",
                      digest, "--report", str(report)], environ={ENV: rehearsal_url})
    assert code == 1
    printed = json.loads(capsys.readouterr().out)
    assert printed == json.loads(report.read_text(encoding="utf-8"))
    assert printed["status"] == "aborted" and "same row version" in printed["error"]
    assert printed["conflicts"] == [{"restaurant_id": restaurant(db, 1)["restaurant_id"],
                                     "source_record_id": real_id(1), "reason": "same_version_content_conflict"}]
    text = report.read_text(encoding="utf-8")
    assert "같은 시각 다른 이름" not in text and "가상식당" not in text and "127.0.0.1" not in text
    assert state(db) == before                                                   # 성공 이력과 분리
