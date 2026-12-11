"""9단계 운영 최초 적재 경로: 비슈퍼유저 적재 역할·권한·071 사전 검사와 공통 적재 코어를 실제 PostgreSQL로 검증한다.

운영 DB·운영 서버에는 접속하지 않는다. 8단계와 같은 일회용 DB(restaurant_080_rehearsal_test_<8 hex>, 071 적용)와
테스트마다 새로 만드는 일회용 역할(restaurant_loader_test_<8 hex>)만 쓰고 끝나면 지운다. 기존 DB의 이름·포트를 운영처럼
바꾸지 않는다. 그래서 "운영 대상 확인"(루프백·5432·playmate·SSL)은 이 컨테이너가 운영으로 인정되지 않는지만 확인하고,
역할·권한·스키마 검사와 적재 트랜잭션은 연결을 직접 넘겨(Python 인자, CLI 옵션 아님) 따로 검증한다.
PLAYMATE_LOCAL_TEST_DB_URL(127.0.0.1:55432의 관리 DB)이 있을 때만 실행한다.
"""

import secrets
from contextlib import closing
from urllib.parse import quote, urlsplit, urlunsplit

import psycopg2
import pytest
from psycopg2 import errors, sql

from database.scripts import import_restaurants as legacy
from database.scripts import import_seoul_restaurants as real
from database.scripts import restaurant_import_core as core
from database.scripts import restaurant_import_production as production
from tests.integration.test_postgres_restaurant_real_import_228 import (  # noqa: F401 (pytest fixtures)
    basic_rows,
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
    initial_document,
    real_id,
    source_row,
    write_manifest,
    write_source,
)

TEST_SUMMARY = {"test": "loader role on a disposable DB; production target verification is not exercised here"}


@pytest.fixture
def loader(rehearsal_url, db):  # noqa: F811
    """문서의 권한 SQL(loader_grants)만 준 일회용 비슈퍼유저 역할. 끝나면 권한·역할을 지운다."""
    role = f"restaurant_loader_test_{secrets.token_hex(4)}"
    password = secrets.token_urlsafe(24)
    database = urlsplit(rehearsal_url).path.lstrip("/")
    run(db, sql.SQL("CREATE ROLE {} LOGIN PASSWORD {} NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION "
                    "NOBYPASSRLS CONNECTION LIMIT 4").format(sql.Identifier(role), sql.Literal(password)))
    try:
        for statement in production.loader_grants(role, database):
            run(db, statement)
        target = urlsplit(rehearsal_url)
        netloc = f"{quote(role)}:{quote(password, safe='')}@{target.hostname}:{target.port}"
        yield {"role": role, "database": database, "url": urlunsplit(target._replace(netloc=netloc))}
    finally:
        run(db, "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE usename = %s", (role,))
        run(db, sql.SQL("DROP OWNED BY {}").format(sql.Identifier(role)))
        run(db, sql.SQL("DROP ROLE {}").format(sql.Identifier(role)))


def as_loader(loader):
    return legacy.connect_local_test_db(loader["url"])


def loader_connect(loader):
    """apply_production·preflight_production의 connect 인자 (테스트 전용). 운영 대상 확인은 별도 테스트에서 본다."""
    return lambda environ, target: (as_loader(loader), TEST_SUMMARY)


@pytest.fixture
def produce(loader, tmp_path):
    counter = iter(range(1000))

    def apply(rows, approved, *, kind=GENERAL, source=None, approve_hash=None, preflight=False, **document_options):
        step = next(counter)
        source = source or write_source(tmp_path / f"source-{step}.csv", rows)
        manifest, digest = write_manifest(tmp_path / f"manifest-{step}.json",
                                          initial_document(source, kind, approved, **document_options))
        options = {"confirm_database": "playmate", "environ": {}, "transformer": EastMetersTransformer(),
                   "initial_load": True, "connect": loader_connect(loader)}
        if preflight:
            return real.preflight_production(source, kind, manifest, **options)
        return real.apply_production(source, kind, manifest, approve_manifest_sha256=approve_hash or digest,
                                     **options)
    return apply


def checks(loader, kind=GENERAL):
    with closing(as_loader(loader)) as connection:
        return production.check_production_database(connection, kind)


def problems(loader):
    with pytest.raises(production.ProductionCheckFailed) as caught:
        checks(loader)
    return "; ".join(caught.value.problems)


# ---------------------------------------------------------------------------------------------- 최소 권한 적재
def test_minimal_loader_role_passes_checks_and_loads_initial_through_the_core(db, loader, produce):  # noqa: F811
    assert checks(loader) == {"role": "ok", "privileges": "ok", "schema_071": "ok",
                              "source_state": {"runs": {}, "restaurants": 0, "recorded": [],
                                               "stored_ids_sha256": None}}
    preflight = produce(basic_rows(), [real_id(1), real_id(2)], preflight=True)
    assert preflight["readiness"] == "ready_for_initial_load" and preflight["approved_count"] == 2
    assert one(db, "SELECT count(*) FROM public.restaurants") == 0               # 사전 점검은 쓰지 않는다
    outcome = produce(basic_rows(), [real_id(1), real_id(2)])
    assert outcome["result"]["inserted"] == 2 and outcome["result"]["import_mode"] == "INITIAL"
    assert run(db, "SELECT source_record_id, visibility, source_snapshot_at FROM public.restaurants ORDER BY 1") == [
        (real_id(1), "VISIBLE", None), (real_id(2), "VISIBLE", None)]
    assert run(db, "SELECT source_kind, import_mode, source_snapshot_at FROM public.restaurant_import_runs") == [
        (GENERAL, "INITIAL", None)]
    assert one(db, "SELECT bool_and(price_range IS NULL AND recommended_menu IS NULL AND business_hours IS NULL) "
                   "FROM public.restaurants")


def test_each_source_is_a_separate_transaction(db, loader, produce):  # noqa: F811
    produce(basic_rows(), [real_id(1)])
    rest = [source_row(1, kind=REST, business_type="커피숍")]
    assert produce(rest, [real_id(1, REST)], kind=REST)["result"]["inserted"] == 1
    assert run(db, "SELECT source_kind, count(*) FROM public.restaurants GROUP BY 1 ORDER BY 1") == [
        (GENERAL, 1), (REST, 1)]


def test_same_manifest_replays_and_other_manifest_is_refused(db, loader, produce, tmp_path):  # noqa: F811
    source = write_source(tmp_path / "fixed.csv", basic_rows())
    produce(None, [real_id(1)], source=source)
    before = state(db)
    manifest, digest = write_manifest(tmp_path / "same.json", initial_document(source, GENERAL, [real_id(1)]))
    again = real.apply_production(source, GENERAL, manifest, approve_manifest_sha256=digest,
                                  confirm_database="playmate", environ={}, transformer=EastMetersTransformer(),
                                  initial_load=True, connect=loader_connect(loader))
    assert again["result"] == {"duplicate_file": 1, "import_mode": "INITIAL"}
    assert produce(None, [real_id(1)], source=source, preflight=True)["readiness"].startswith("initial_already")
    with pytest.raises(legacy.ImportAborted, match="already has 1 run"):
        produce(None, [real_id(1), real_id(2)], source=source)                  # 다른 승인 파일
    with pytest.raises(legacy.ImportAborted, match="already has 1 run"):
        produce(basic_rows() + [source_row(9)], [real_id(1)])                   # 다른 원본
    assert state(db) == before


def test_source_with_existing_restaurants_is_refused(db, loader, produce):  # noqa: F811
    run(db, """INSERT INTO public.restaurants (source_kind, source_record_id, category_code, name, latitude, longitude,
                   distance_m, walk_minutes, source_collected_at)
               VALUES (%s, %s, 'KOREAN', '기존 가게', 37.48, 126.88, 10, 1, '2026-10-01')""", (GENERAL, real_id(5)))
    before = state(db)
    assert produce(basic_rows(), [real_id(1)], preflight=True)["readiness"].startswith("blocked")
    with pytest.raises(legacy.ImportAborted, match="without restaurants"):
        produce(basic_rows(), [real_id(1)])
    assert state(db) == before


def test_failure_after_inserts_rolls_back_everything(db, loader, produce, monkeypatch):  # noqa: F811
    def fail(*args, **kwargs):
        raise legacy.ImportAborted("history write failed (test)")
    monkeypatch.setattr(core, "write_history", fail)
    with pytest.raises(legacy.ImportAborted, match="history write failed"):
        produce(basic_rows(), [real_id(1), real_id(2)])
    assert one(db, "SELECT count(*) FROM public.restaurants") == 0
    assert one(db, "SELECT count(*) FROM public.restaurant_import_runs") == 0


FORBIDDEN = {
    "delete": "DELETE FROM public.restaurants",
    "update": "UPDATE public.restaurants SET name = 'x'",
    "truncate": "TRUNCATE public.restaurants",
    "delete_history": "DELETE FROM public.restaurant_import_runs",
    "update_history": "UPDATE public.restaurant_import_runs SET input_rows = 1",
    "insert_price": ("INSERT INTO public.restaurants (source_kind, source_record_id, category_code, name, latitude, "
                     "longitude, distance_m, walk_minutes, source_collected_at, price_range) VALUES ('SEOUL_GENERAL', "
                     "'3000000-101-2020-99999', 'KOREAN', 'x', 37.48, 126.88, 1, 1, now(), '1만원')"),
    "insert_review": "INSERT INTO public.restaurant_reviews (restaurant_id, member_id, rating) VALUES (1, 1, 5)",
    "insert_category": "INSERT INTO public.restaurant_categories VALUES ('NEW', '새 종류', 99)",
    "create_table": "CREATE TABLE public.loader_probe (id int)",
    "alter_table": "ALTER TABLE public.restaurants ADD COLUMN probe int",
    "drop_table": "DROP TABLE public.restaurant_scraps",
    "setval": "SELECT setval(pg_get_serial_sequence('public.restaurants', 'restaurant_id'), 1000)",
    "members": "DELETE FROM public.members",
}


@pytest.mark.parametrize("case", sorted(FORBIDDEN))
def test_loader_role_cannot_change_anything_else(db, loader, produce, case):  # noqa: F811
    produce(basic_rows(), [real_id(1), real_id(2)])
    before = state(db)
    with closing(as_loader(loader)) as connection, pytest.raises(errors.InsufficientPrivilege), connection, \
            connection.cursor() as cursor:
        cursor.execute(FORBIDDEN[case])
    assert state(db) == before


# ---------------------------------------------------------------------------------------------- 권한 과다·부족 거부
OVER = {
    "update_table": ("GRANT UPDATE ON public.restaurants TO {role}", "적재 외 쓰기 권한"),
    "update_column": ("GRANT UPDATE (name) ON public.restaurants TO {role}", "적재 외 쓰기 권한"),
    "delete_history": ("GRANT DELETE ON public.restaurant_import_runs TO {role}", "적재 외 쓰기 권한"),
    "truncate": ("GRANT TRUNCATE ON public.restaurants TO {role}", "적재 외 쓰기 권한"),
    "insert_all_columns": ("GRANT INSERT ON public.restaurants TO {role}", "쓰지 않는 컬럼 INSERT"),
    "other_table": ("GRANT INSERT ON public.restaurant_reviews TO {role}", "적재 외 쓰기 권한"),
    "members": ("GRANT UPDATE ON public.members TO {role}", "public.members"),
    "schema_create": ("GRANT CREATE ON SCHEMA public TO {role}", "스키마 CREATE"),
    "database_create": ("GRANT CREATE ON DATABASE {database} TO {role}", "DB CREATE"),
    "createdb": ("ALTER ROLE {role} CREATEDB", "rolcreatedb"),
    "createrole": ("ALTER ROLE {role} CREATEROLE", "rolcreaterole"),
    "write_all_data": ("GRANT pg_write_all_data TO {role}", "다른 역할"),
    "sequence_update": ("GRANT UPDATE ON SEQUENCE public.restaurants_restaurant_id_seq TO {role}", "시퀀스"),
    "missing_select": ("REVOKE SELECT ON public.restaurant_categories FROM {role}", "restaurant_categories SELECT"),
    "missing_insert_column": ("REVOKE INSERT (result_counts) ON public.restaurant_import_runs FROM {role}",
                              "INSERT 권한 없는 적재 컬럼"),
}


@pytest.mark.parametrize("case", sorted(OVER))
def test_wrong_privileges_are_refused_before_any_write(db, loader, produce, case):  # noqa: F811
    statement, message = OVER[case]
    run(db, statement.format(role=loader["role"], database=loader["database"]))
    assert message in problems(loader)
    with pytest.raises(production.ProductionCheckFailed, match=message):
        produce(basic_rows(), [real_id(1)])
    assert one(db, "SELECT count(*) FROM public.restaurants") == 0
    assert one(db, "SELECT count(*) FROM public.restaurant_import_runs") == 0


def test_superuser_connection_is_refused(rehearsal_url):  # noqa: F811
    with closing(legacy.connect_local_test_db(rehearsal_url)) as connection, \
            pytest.raises(production.ProductionCheckFailed) as caught:
        production.check_production_database(connection, GENERAL)
    text = "; ".join(caught.value.problems)
    assert "rolsuper" in text and "적재 외 쓰기 권한" in text and "스키마 CREATE" in text


# ---------------------------------------------------------------------------------------------- 071 사전 검사
SCHEMA = {
    "no_071": (("DROP TABLE public.restaurant_scraps, public.restaurant_reviews, public.restaurants, "
                "public.restaurant_import_runs, public.restaurant_categories"), "테이블 없음 (071 미적용)"),
    "old_071_without_mode": ("ALTER TABLE public.restaurant_import_runs DROP COLUMN import_mode CASCADE",
                             "restaurant_import_runs.import_mode 컬럼 없음"),
    "no_initial_index": ("DROP INDEX public.uq_restaurant_import_runs_initial", "INITIAL 부분 UNIQUE"),
    "no_source_key": ("ALTER TABLE public.restaurants DROP CONSTRAINT uq_restaurants_source", "출처 복합 키"),
    "no_category_fk": ("ALTER TABLE public.restaurants DROP CONSTRAINT fk_restaurants_category", "외래키"),
    "no_distance_check": ("ALTER TABLE public.restaurants DROP CONSTRAINT ck_restaurants_visible_distance",
                          "공개 거리 제약"),
    "missing_category": ("DELETE FROM public.restaurant_categories WHERE category_code = 'ETC'", "8종 중 7종"),
}


@pytest.mark.parametrize("case", sorted(SCHEMA))
def test_missing_or_old_071_is_refused(db, loader, produce, case):  # noqa: F811
    statement, message = SCHEMA[case]
    run(db, statement)
    assert message in problems(loader)
    with pytest.raises(production.ProductionCheckFailed, match=message.replace("(", r"\(").replace(")", r"\)")):
        produce(basic_rows(), [real_id(1)])


# ---------------------------------------------------------------------------------------------- 운영 대상 확인
def test_rehearsal_container_is_not_accepted_as_the_production_target(loader):
    """실제 연결로 확인: 포트 55432·DB 이름·역할 이름·SSL 미사용이 모두 운영 정책과 다르다."""
    with closing(as_loader(loader)) as connection:
        with pytest.raises(legacy.ConnectedTargetRefused, match="연결 상대"):
            production.verify_production_target(connection)
        same_socket = production.ProductionTarget(port=55432)
        with pytest.raises(legacy.ConnectedTargetRefused) as caught:
            production.verify_production_target(connection, same_socket)
        message = str(caught.value)
        assert "DB 이름" in message and "적재 전용 역할" in message and "SSL" in message
        assert "서버 포트" not in message and "주 버전" not in message      # 컨테이너 내부 5432, PostgreSQL 18
        exact = production.ProductionTarget(port=55432, dbname=loader["database"], user=loader["role"])
        with pytest.raises(legacy.ConnectedTargetRefused, match="^이 연결이 SSL을 쓰지 않습니다$"):
            production.verify_production_target(connection, exact)


def test_production_connection_requires_ssl_and_hides_secrets(loader):
    """sslmode=require 고정: SSL을 지원하지 않는 서버에는 접속 단계에서 거부되고 비밀번호·주소는 출력하지 않는다."""
    password = urlsplit(loader["url"]).password
    target = production.ProductionTarget(port=55432, dbname=loader["database"], user=loader["role"])
    with pytest.raises(legacy.ApplyRefused) as caught:
        production.connect_production({production.PASSWORD_ENV: password}, target)
    assert "SSL 연결 불가" in str(caught.value)
    assert password not in str(caught.value) and loader["role"] not in str(caught.value)


def test_wrong_password_is_refused_without_details(loader):
    target = production.ProductionTarget(port=55432, dbname=loader["database"], user=loader["role"])
    params = dict(production.production_params({production.PASSWORD_ENV: "wrong-password"}, target),
                  sslmode="disable")
    with pytest.raises(psycopg2.OperationalError) as caught:
        psycopg2.connect(**params)
    assert production.connect_failure_reason(caught.value) == "인증 실패"
