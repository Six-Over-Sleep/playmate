"""8-1단계 최초 적재(INITIAL): 공급자 스냅샷 시각 없이 빈 출처에만 승인 후보를 등록한다.

8단계 리허설 테스트와 같은 일회용 DB(restaurant_080_rehearsal_test_<8 hex>, 071 적용)와 합성 원본·합성 승인
자료만 쓴다. PLAYMATE_LOCAL_TEST_DB_URL(127.0.0.1:55432의 관리 DB)이 있을 때만 실행한다.
"""

import threading
import time
from contextlib import closing

import pytest
from psycopg2 import errors

from database.scripts import import_restaurants as legacy
from database.scripts import import_seoul_restaurants as real
from database.scripts import restaurant_import_core as core
from tests.integration.test_postgres_restaurant_real_import_228 import (  # noqa: F401 (pytest fixtures)
    ENV,
    basic_rows,
    db,
    one,
    rehearsal_url,
    restaurant,
    run,
    state,
)
from tests.seoul_real_source import (
    COLLECTED,
    GENERAL,
    REST,
    T1,
    EastMetersTransformer,
    initial_document,
    later,
    manifest_document,
    real_id,
    source_row,
    write_manifest,
    write_source,
)


@pytest.fixture
def initial(rehearsal_url, tmp_path):  # noqa: F811
    counter = iter(range(1000))

    def apply(rows, approved, *, kind=GENERAL, flag=True, snapshot_times=None, approve_hash=None,
              document_change=None, source=None, batch_size=core.BATCH_SIZE):
        step = next(counter)
        source = source or write_source(tmp_path / f"source-{step}.csv", rows)
        document = (manifest_document(source, kind, approved, **snapshot_times) if snapshot_times is not None
                    else initial_document(source, kind, approved))
        if document_change:
            document_change(document)
        manifest, digest = write_manifest(tmp_path / f"manifest-{step}.json", document)
        return real.apply_reviewed(
            source, kind, manifest, approve_manifest_sha256=approve_hash or digest, environ={ENV: rehearsal_url},
            transformer=EastMetersTransformer(), initial_load=flag, batch_size=batch_size)
    return apply


def history(db):  # noqa: F811
    return run(db, "SELECT source_kind, import_mode, source_snapshot_at, source_collected_at, input_rows "
                   "FROM public.restaurant_import_runs ORDER BY 1")


def no_connection(monkeypatch):
    monkeypatch.setattr(real, "connect_local_test_db", lambda *a: pytest.fail("refused input must not connect"))


# ---------------------------------------------------------------------------------------------- 성공
def test_initial_load_registers_only_approved_candidates_without_snapshot_time(db, initial):  # noqa: F811
    result = initial(basic_rows(), [real_id(1), real_id(2)])
    assert (result["inserted"], result["unapproved_new"], result["ineligible_new"]) == (2, 1, 5)
    assert (result["import_mode"], result["supplier_snapshot"]) == ("INITIAL", "unverified")
    assert result["approval"]["mode"] == "INITIAL"
    assert result["approval"]["snapshot_basis_type"] == "NONE_INITIAL_LOAD"
    stored = run(db, "SELECT source_record_id, visibility, business_status, source_snapshot_at, source_collected_at "
                     "FROM public.restaurants ORDER BY source_record_id")
    assert stored == [(real_id(1), "VISIBLE", "LICENSE_ACTIVE", None, COLLECTED),
                      (real_id(2), "VISIBLE", "LICENSE_ACTIVE", None, COLLECTED)]
    assert restaurant(db, 8) is None                                    # 승인 안 된 자동 후보는 등록하지 않는다
    # 스냅샷 시각을 다운로드·수집·최대 갱신 시각으로 채우지 않는다
    assert history(db) == [(GENERAL, "INITIAL", None, COLLECTED, 8)]


def test_initial_loads_are_independent_per_source_kind(db, initial):  # noqa: F811
    initial(basic_rows(), [real_id(1)])
    rest = [source_row(1, kind=REST, business_type="커피숍"), source_row(2, kind=REST, business_type="커피숍")]
    assert initial(rest, [real_id(1, REST)], kind=REST)["inserted"] == 1
    assert [(kind, mode) for kind, mode, *_ in history(db)] == [(GENERAL, "INITIAL"), (REST, "INITIAL")]
    assert one(db, "SELECT count(*) FROM public.restaurants") == 2


# ---------------------------------------------------------------------------------------------- 접속 전 거부
def test_initial_manifest_without_flag_is_refused_before_connecting(db, initial, monkeypatch):  # noqa: F811
    no_connection(monkeypatch)
    with pytest.raises(real.ManifestError, match="needs --initial-load"):
        initial(basic_rows(), [real_id(1)], flag=False)
    assert one(db, "SELECT count(*) FROM public.restaurant_import_runs") == 0


@pytest.mark.parametrize(("flag", "message"), [(False, "supplier_snapshot.at"), (True, "supplier_snapshot.at")])
def test_snapshot_mode_with_null_time_is_refused(db, initial, monkeypatch, flag, message):  # noqa: F811
    no_connection(monkeypatch)
    times = {"snapshot": None, "collected": COLLECTED}
    with pytest.raises(real.ManifestError, match=message):
        initial(basic_rows(), [real_id(1)], flag=flag, snapshot_times=times)
    assert one(db, "SELECT count(*) FROM public.restaurant_import_runs") == 0


INVALID = {
    "approve_hash": (dict(approve_hash="f" * 64), "differs from the approved hash"),
    "source_hash": (dict(document_change=lambda d: d["source"].update(file_sha256="0" * 64)), "hash, size or row"),
    "source_rows": (dict(document_change=lambda d: d["source"].update(input_rows=7)), "hash, size or row"),
    "snapshot_time": (dict(document_change=lambda d: d["supplier_snapshot"].update(at="2026-10-30 06:00:00")),
                      "at = null"),
    "unapproved_type": (dict(), "business_type_review"),
    "old_license": (dict(document_change=lambda d: d["source"].update(license="공공누리 제1유형(출처표시)")),
                    "official usage terms"),
}


@pytest.mark.parametrize("case", sorted(INVALID))
def test_invalid_initial_approval_is_refused_before_connecting(db, initial, monkeypatch, case):  # noqa: F811
    options, message = INVALID[case]
    no_connection(monkeypatch)
    approved = [real_id(5)] if case == "unapproved_type" else [real_id(1)]
    with pytest.raises(real.ApplyRefused, match=message):
        initial(basic_rows(), approved, **options)
    assert one(db, "SELECT count(*) FROM public.restaurants") == 0


# ---------------------------------------------------------------------------------------------- 빈 출처만
def test_initial_load_is_refused_when_restaurants_exist(db, initial):  # noqa: F811
    run(db, """INSERT INTO public.restaurants (source_kind, source_record_id, category_code, name, latitude, longitude,
                   distance_m, walk_minutes, source_collected_at, price_range)
               VALUES (%s, %s, 'KOREAN', '기존 가게', 37.48, 126.88, 10, 1, %s, '8,000원')""",
        (GENERAL, real_id(1), COLLECTED))
    rid = restaurant(db, 1)["restaurant_id"]
    run(db, "INSERT INTO public.restaurant_reviews (restaurant_id, member_id, rating, content) "
            "VALUES (%s, 1, 4, '기존 후기')", (rid,))
    run(db, "INSERT INTO public.restaurant_scraps (restaurant_id, member_id) VALUES (%s, 2)", (rid,))
    before = state(db)
    with pytest.raises(core.ImportAborted, match="without restaurants"):
        initial(basic_rows(), [real_id(1), real_id(2)])
    assert state(db) == before                                          # 기존 음식점·후기·스크랩 그대로
    # 다른 출처는 여전히 비어 있으므로 최초 적재할 수 있다
    assert initial([source_row(1, kind=REST)], [real_id(1, REST)], kind=REST)["inserted"] == 1


@pytest.mark.parametrize("mode", ["SNAPSHOT", "INITIAL"])
def test_initial_load_is_refused_when_only_history_exists(db, initial, mode):  # noqa: F811
    run(db, """INSERT INTO public.restaurant_import_runs
               (source_kind, source_sha256, import_mode, source_snapshot_at, source_collected_at, input_rows,
                result_counts) VALUES (%s, repeat('b', 64), %s, %s, %s, 1, '{}')""",
        (GENERAL, mode, T1 if mode == "SNAPSHOT" else None, COLLECTED))
    before = state(db)
    with pytest.raises(core.ImportAborted, match="without import history"):
        initial(basic_rows(), [real_id(1)])
    assert state(db) == before and one(db, "SELECT count(*) FROM public.restaurants") == 0


# ---------------------------------------------------------------------------------------------- 재시도·후속 차단
def test_same_initial_replay_inserts_nothing_and_other_manifest_is_refused(db, initial, tmp_path):  # noqa: F811
    source = write_source(tmp_path / "first.csv", basic_rows())
    initial(None, [real_id(1), real_id(2)], source=source)
    before = state(db)
    assert initial(None, [real_id(1), real_id(2)], source=source) == {"duplicate_file": 1, "import_mode": "INITIAL"}
    assert state(db) == before
    with pytest.raises(core.ImportAborted, match="without import history"):
        initial(None, [real_id(1)], source=source)                     # 같은 원본, 다른 승인 내용
    assert state(db) == before


def test_follow_up_files_are_blocked_after_initial_load(db, initial):  # noqa: F811
    initial(basic_rows(), [real_id(1)])
    before = state(db)
    newer = [source_row(1, name="바뀐 이름", modified=T1.replace(day=5)), source_row(9)]
    with pytest.raises(core.ImportAborted, match="without import history"):
        initial(newer, [real_id(9)])                                    # 다른 원본으로 다시 최초 적재
    # 공급자 기준 시각이 있는 후속 원본도 기준선 확정 전에는 자동 전환하지 않는다
    with pytest.raises(core.ImportAborted, match="follow-up loads are blocked"):
        initial(newer, [real_id(9)], flag=False, snapshot_times=later(10))
    assert state(db) == before


# ---------------------------------------------------------------------------------------------- 동시성
def test_concurrent_initial_load_is_refused_by_the_import_lock(db, initial, rehearsal_url):  # noqa: F811
    with closing(legacy.connect_local_test_db(rehearsal_url)) as other:
        with other.cursor() as cursor:                                  # 진행 중인 다른 적재가 잠금을 잡은 상태
            cursor.execute("SELECT pg_advisory_xact_lock(%s)", (legacy.IMPORT_LOCK_KEY,))
            with pytest.raises(core.ImportAborted, match="advisory lock"):
                initial(basic_rows(), [real_id(1)])
        other.rollback()
    assert one(db, "SELECT count(*) FROM public.restaurant_import_runs") == 0
    assert initial(basic_rows(), [real_id(1)])["inserted"] == 1


@pytest.mark.parametrize("same_file", [True, False])
def test_parallel_initial_loads_cannot_both_succeed_without_the_lock(db, rehearsal_url, tmp_path, monkeypatch,  # noqa: F811
                                                                     same_file):
    # 잠금을 거치지 않은 두 번째 요청도 DB 제약(음식점 키 UNIQUE 또는 출처별 INITIAL 1건 인덱스)에서 실패한다
    first_source = write_source(tmp_path / "a.csv", basic_rows())
    second_source = first_source if same_file else write_source(tmp_path / "b.csv", [*basic_rows(), source_row(9)])
    second_ids = [real_id(1)] if same_file else [real_id(9)]
    first_manifest, first_digest = write_manifest(tmp_path / "a.json",
                                                  initial_document(first_source, GENERAL, [real_id(1)]))
    second_manifest, second_digest = write_manifest(tmp_path / "b.json",
                                                    initial_document(second_source, GENERAL, second_ids))
    approval = real.parse_manifest(first_manifest.read_bytes())
    parsed, prepared = real.load_source(first_source, GENERAL, EastMetersTransformer())
    holder = legacy.connect_local_test_db(rehearsal_url)
    outcome = {}
    try:
        with holder.cursor() as cursor:                                 # 첫 요청: 쓰기까지 끝내고 커밋 전
            first = core.apply_initial_transaction(
                cursor, parsed, list(prepared.values()), collected_at=approval.collected_at,
                batch_size=core.BATCH_SIZE, approved_keys=approval.approved_ids, approval=approval.history())
        assert first["inserted"] == 1
        monkeypatch.setattr(core, "_acquire_lock", lambda cursor: None)

        def second():
            try:
                outcome["result"] = real.apply_reviewed(
                    second_source, GENERAL, second_manifest, approve_manifest_sha256=second_digest,
                    environ={ENV: rehearsal_url}, transformer=EastMetersTransformer(), initial_load=True)
            except Exception as error:  # noqa: BLE001 - 검증 대상 예외를 스레드 밖으로 전달
                outcome["error"] = error
        worker = threading.Thread(target=second)
        worker.start()
        deadline = time.monotonic() + 20
        while one(db, "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() "
                      "AND wait_event_type = 'Lock'") == 0:
            assert worker.is_alive() and time.monotonic() < deadline, outcome
            time.sleep(0.05)
        holder.commit()
        worker.join(30)
    finally:
        holder.close()
    assert "result" not in outcome and isinstance(outcome.get("error"), errors.UniqueViolation)
    assert history(db) == [(GENERAL, "INITIAL", None, COLLECTED, 8)]
    assert run(db, "SELECT source_record_id FROM public.restaurants") == [(real_id(1),)]


# ---------------------------------------------------------------------------------------------- 원자성
def test_failure_after_inserts_rolls_back_everything(db, initial, monkeypatch):  # noqa: F811
    original = core.write_initial_inserts

    def fail_after_inserts(cursor, inserts, batch_size):
        original(cursor, inserts, batch_size)
        raise RuntimeError("simulated failure after initial inserts")
    monkeypatch.setattr(core, "write_initial_inserts", fail_after_inserts)
    with pytest.raises(RuntimeError, match="simulated failure"):
        initial(basic_rows(), [real_id(1), real_id(2)], batch_size=1)
    assert one(db, "SELECT count(*) FROM public.restaurants") == 0
    assert one(db, "SELECT count(*) FROM public.restaurant_import_runs") == 0


def test_history_insert_failure_rolls_back_restaurants(db, initial, monkeypatch):  # noqa: F811
    original = core.write_history

    def invalid_history(cursor, source, mode, snapshot_at, collected_at, result):
        # DB 제약(ck_restaurant_import_runs_mode_snapshot)에 걸리는 이력: INITIAL에 시각을 넣는다
        original(cursor, source, mode, T1, collected_at, result)
    monkeypatch.setattr(core, "write_history", invalid_history)
    with pytest.raises(errors.CheckViolation, match="ck_restaurant_import_runs_mode_snapshot"):
        initial(basic_rows(), [real_id(1), real_id(2)])
    assert one(db, "SELECT count(*) FROM public.restaurants") == 0
    assert one(db, "SELECT count(*) FROM public.restaurant_import_runs") == 0


def test_initial_insert_never_overwrites_a_stored_row(db, rehearsal_url, tmp_path):  # noqa: F811
    # 빈 출처 확인 뒤 같은 키가 생겨도 ON CONFLICT로 덮어쓰지 않고 실패한다 (트랜잭션 내부 직접 호출)
    source = write_source(tmp_path / "a.csv", basic_rows())
    approval = real.parse_manifest(write_manifest(tmp_path / "a.json",
                                                  initial_document(source, GENERAL, [real_id(1)]))[0].read_bytes())
    parsed, prepared = real.load_source(source, GENERAL, EastMetersTransformer())
    plan = [p for p in prepared.values() if p.license.source_record_id == real_id(1)]
    with closing(legacy.connect_local_test_db(rehearsal_url)) as connection:
        with connection.cursor() as cursor:
            counts, review, hides, conflicts = core.Counter(), [], [], []
            inserts, _ = core.select_changes(plan, {}, counts, review, hides, conflicts, collected_at=COLLECTED,
                                             snapshot_at=None, publish_new=True, approved_keys=approval.approved_ids)
            core.write_initial_inserts(cursor, inserts, core.BATCH_SIZE)
            with pytest.raises(errors.UniqueViolation):
                core.write_initial_inserts(cursor, inserts, core.BATCH_SIZE)
        connection.rollback()
    assert one(db, "SELECT count(*) FROM public.restaurants") == 0
