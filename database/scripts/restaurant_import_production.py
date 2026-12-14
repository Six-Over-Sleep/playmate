"""운영 DB 최초 적재(9단계)의 접속 대상·역할·권한·스키마 사전 검사.

적재 업무 로직은 없다. 적재는 import_seoul_restaurants.apply_reviewed가 restaurant_import_core의
apply_initial_transaction을 그대로 호출한다. 이 모듈은 그 전에 "어디에, 누구로, 어떤 구조에" 쓰는지만 확인한다.

대상 정책 (코드 고정, 비밀값 없음):
- 접속: 127.0.0.1:5432, DB playmate, 적재 전용 역할 playmate_restaurant_loader, sslmode=require.
- 사용자 입력 DSN을 받지 않는다. 비밀번호만 PLAYMATE_RESTAURANT_LOADER_PASSWORD 또는 대화형 입력으로 받는다.
- PG로 시작하는 환경변수가 하나라도 있으면 거부한다 (libpq 기본값이 대상·인증·세션 설정을 바꿀 수 있다).
- 접속 뒤 실제 TCP 상대(getpeername), current_database(), current_user·session_user, inet_server_port(),
  서버 주 버전, 이 연결의 SSL 사용 여부를 다시 확인한다.

한계: 루프백 주소·포트·DB 이름·역할 이름은 "이 서버의 이 DB"를 가리킬 뿐, 그 서버가 운영 EC2라는 것을 인증하지 않는다.
sslmode=require는 암호화만 하고 서버 인증서를 검증하지 않는다. 운영 위치는 승인된 SSM 세션에서 실행한다는 절차로 보장한다.

ProductionTarget·driver_connect·peer_of 인자는 테스트에서만 바꾼다. CLI에는 대상을 바꾸는 옵션이 없다.
"""

import getpass
import hashlib
import os
import re
import sys
from collections import Counter
from dataclasses import dataclass

from backend.app.core.schema_check import (
    RESTAURANT_IMPORT_COLUMNS,
    RESTAURANT_TABLES,
    _has_restaurant_import_keys,
    _has_restaurant_source_key,
    _has_restaurant_visible_distance_check,
)
from database.scripts.import_restaurants import (
    CATEGORY_CODES,
    ApplyRefused,
    ConnectedTargetRefused,
    connected_peer,
)
from database.scripts.restaurant_import_core import COLUMNS

PASSWORD_ENV = "PLAYMATE_RESTAURANT_LOADER_PASSWORD"
APPLICATION_NAME = "playmate_restaurant_import_production"
# 적재가 값을 넣는 컬럼 (restaurant_import_core.write_history). applied_at은 기본값.
RUN_COLUMNS = ("source_kind", "source_sha256", "import_mode", "source_snapshot_at", "source_collected_at",
               "input_rows", "result_counts")
# INSERT를 허용하는 표와 컬럼. 이 밖의 모든 표·컬럼 쓰기 권한은 거부한다.
INSERT_COLUMNS = {"restaurants": COLUMNS, "restaurant_import_runs": RUN_COLUMNS}
# 읽기 권한이 필요한 표 (잠금 뒤 빈 출처 확인, 카테고리 8종 확인)
SELECT_TABLES = ("restaurants", "restaurant_import_runs", "restaurant_categories")
WRITE_PRIVILEGES = ("UPDATE", "DELETE", "TRUNCATE", "REFERENCES", "TRIGGER", "MAINTAIN")
ROLE_ATTRIBUTES = ("rolsuper", "rolcreaterole", "rolcreatedb", "rolreplication", "rolbypassrls")


@dataclass(frozen=True, slots=True)
class ProductionTarget:
    host: str = "127.0.0.1"
    port: int = 5432
    dbname: str = "playmate"
    user: str = "playmate_restaurant_loader"
    server_port: int = 5432
    server_major: int = 18


PRODUCTION_TARGET = ProductionTarget()


class ProductionCheckFailed(ApplyRefused):
    """접속은 됐지만 역할·권한·스키마가 운영 최초 적재 조건과 다르다. problems: 비밀값 없는 문장 목록."""

    def __init__(self, problems):
        self.problems = list(problems)
        super().__init__("운영 사전 검사 실패: " + "; ".join(self.problems))


IDENTIFIER = re.compile(r"[a-z_][a-z0-9_]{0,62}")


def loader_grants(role=PRODUCTION_TARGET.user, database=PRODUCTION_TARGET.dbname):
    """적재 전용 역할에 주는 권한 (DBA가 071 적용 뒤 관리자 역할로 실행). 역할 생성·비밀번호는 포함하지 않는다.
    DELETE·UPDATE·TRUNCATE·DDL, 다른 표 쓰기, 적재에 쓰지 않는 컬럼(가격·메뉴·영업시간·ID·시각) INSERT는 주지 않는다."""
    if not IDENTIFIER.fullmatch(role) or not IDENTIFIER.fullmatch(database):
        raise ValueError("role and database must be plain lowercase identifiers")
    return [
        f"GRANT CONNECT ON DATABASE {database} TO {role};",
        f"GRANT USAGE ON SCHEMA public TO {role};",
        f"GRANT SELECT ON public.restaurants, public.restaurant_import_runs, public.restaurant_categories TO {role};",
        f"GRANT INSERT ({', '.join(COLUMNS)}) ON public.restaurants TO {role};",
        f"GRANT INSERT ({', '.join(RUN_COLUMNS)}) ON public.restaurant_import_runs TO {role};",
    ]


# ---------------------------------------------------------------------------------------------------------------
# 접속 전
# ---------------------------------------------------------------------------------------------------------------
def refuse_libpq_environment(*environments):
    """libpq는 실제 프로세스 환경을 읽는다. PG* 변수는 이름만 보고하고 값은 출력하지 않는다."""
    names = sorted({name for environ in environments for name in environ if name.upper().startswith("PG")})
    if names:
        raise ApplyRefused(f"PG로 시작하는 환경변수가 있으면 운영 적재를 하지 않습니다 (값은 출력하지 않음): {names}")


def read_password(environ, *, prompt=getpass.getpass, interactive=None):
    password = environ.get(PASSWORD_ENV)
    if password:
        return password
    interactive = sys.stdin.isatty() if interactive is None else interactive
    if not interactive:
        raise ApplyRefused(f"{PASSWORD_ENV}가 없고 대화형 입력도 할 수 없습니다")
    password = prompt("적재 전용 역할 비밀번호: ")
    if not password:
        raise ApplyRefused("비밀번호가 비어 있습니다")
    return password


def production_params(environ=None, target: ProductionTarget = PRODUCTION_TARGET, *, prompt=getpass.getpass,
                      interactive=None):
    """고정 대상 정책으로 libpq 접속 인자를 만든다. hostaddr를 직접 주어 이름 해석·환경변수의 영향을 없앤다."""
    environ = os.environ if environ is None else environ
    refuse_libpq_environment(environ, os.environ)
    return {
        "host": target.host, "hostaddr": target.host, "port": str(target.port), "dbname": target.dbname,
        "user": target.user, "password": read_password(environ, prompt=prompt, interactive=interactive),
        "sslmode": "require", "gssencmode": "disable", "connect_timeout": "5",
        "application_name": APPLICATION_NAME,
    }


# ---------------------------------------------------------------------------------------------------------------
# 접속 직후: 실제 대상 확인
# ---------------------------------------------------------------------------------------------------------------
def verify_production_target(connection, target: ProductionTarget = PRODUCTION_TARGET, peer_of=connected_peer):
    """실제 연결이 고정 정책과 같은지 확인하고 비밀값 없는 요약을 돌려준다. 다르면 ConnectedTargetRefused."""
    peer = peer_of(connection)
    if peer is None or (peer[0], peer[1]) != (target.host, target.port):
        raise ConnectedTargetRefused("실제 연결 상대가 운영 대상(루프백 주소·포트)과 다릅니다")
    with connection.cursor() as cursor:
        cursor.execute("""
            SELECT current_database(), current_user, session_user, inet_server_port(),
                   current_setting('server_version_num')::int, current_setting('server_version'),
                   ssl.ssl, ssl.version
            FROM (SELECT 1) AS one
            LEFT JOIN pg_catalog.pg_stat_ssl AS ssl ON ssl.pid = pg_catalog.pg_backend_pid()
        """)
        database, user, session_user, server_port, version_num, version, ssl, ssl_version = cursor.fetchone()
    connection.rollback()
    problems = []
    if database != target.dbname:
        problems.append("접속한 DB 이름이 운영 대상과 다릅니다")
    if user != target.user or session_user != target.user:
        problems.append("접속 역할이 적재 전용 역할이 아닙니다")
    if server_port != target.server_port:
        problems.append("서버 포트가 운영 대상과 다릅니다")
    if version_num // 10000 != target.server_major:
        problems.append(f"PostgreSQL 주 버전이 {target.server_major}가 아닙니다")
    if ssl is not True or not getattr(getattr(connection, "info", None), "ssl_in_use", False):
        problems.append("이 연결이 SSL을 쓰지 않습니다")
    if problems:
        raise ConnectedTargetRefused("; ".join(problems))
    return {"database": database, "user": user, "peer": f"{peer[0]}:{peer[1]}", "server_port": server_port,
            "server_version": version, "ssl": True, "ssl_version": ssl_version}


def connect_production(environ=None, target: ProductionTarget = PRODUCTION_TARGET, *, driver_connect=None,
                       peer_of=connected_peer, prompt=getpass.getpass, interactive=None):
    """(connection, target_summary). 접속 실패·대상 불일치는 ApplyRefused이며 주소·비밀번호를 출력하지 않는다."""
    params = production_params(environ, target, prompt=prompt, interactive=interactive)
    if driver_connect is None:
        import psycopg2

        driver_connect = psycopg2.connect
    try:
        connection = driver_connect(**params)
    except Exception as error:      # noqa: BLE001 - 드라이버 메시지에 접속 정보가 섞일 수 있어 분류만 남긴다
        raise ApplyRefused(f"운영 DB에 접속하지 못했습니다 ({connect_failure_reason(error)})") from None
    finally:
        params.pop("password", None)
    try:
        summary = verify_production_target(connection, target, peer_of)
    except BaseException:
        connection.close()
        raise
    return connection, summary


def connect_failure_reason(error):
    text = str(error).lower()
    if "ssl" in text:
        return "SSL 연결 불가"
    if "password" in text or "authentication" in text:
        return "인증 실패"
    if "does not exist" in text:
        return "DB 또는 역할 없음"
    if "refused" in text or "timeout" in text or "timed out" in text:
        return "서버 응답 없음"
    return type(error).__name__


# ---------------------------------------------------------------------------------------------------------------
# 역할·권한·스키마 (읽기 전용)
# ---------------------------------------------------------------------------------------------------------------
def _fetch(cursor, statement, params=None):
    cursor.execute(statement, params)
    return cursor.fetchall()


def role_problems(cursor):
    """슈퍼유저 등 위험 속성과 다른 역할 소속을 거부한다 (SET ROLE로 권한을 넓히지 못하게)."""
    columns = ", ".join(ROLE_ATTRIBUTES)
    values = _fetch(cursor, f"SELECT {columns} FROM pg_catalog.pg_roles WHERE rolname = current_user")[0]
    problems = [f"역할 속성 {name} 사용 중" for name, value in zip(ROLE_ATTRIBUTES, values, strict=True) if value]
    memberships = _fetch(cursor, """
        SELECT count(*) FROM pg_catalog.pg_auth_members
        WHERE member = (SELECT oid FROM pg_catalog.pg_roles WHERE rolname = current_user)
    """)[0][0]
    if memberships:
        problems.append(f"다른 역할 {memberships}개에 소속됨 (상속·SET ROLE로 권한이 넓어질 수 있음)")
    return problems


def privilege_problems(cursor):
    """필요한 권한은 모두 있고, 그 밖의 쓰기·DDL 권한은 하나도 없어야 한다."""
    problems = []
    if not _fetch(cursor, "SELECT has_database_privilege(current_database(), 'CONNECT')")[0][0]:
        problems.append("DB CONNECT 권한 없음")
    if _fetch(cursor, "SELECT has_database_privilege(current_database(), 'CREATE')")[0][0]:
        problems.append("DB CREATE 권한 있음")
    if not _fetch(cursor, "SELECT has_schema_privilege('public', 'USAGE')")[0][0]:
        problems.append("public 스키마 USAGE 권한 없음")
    creatable = _fetch(cursor, """
        SELECT nspname FROM pg_catalog.pg_namespace
        WHERE nspname NOT LIKE 'pg\\_%' AND nspname <> 'information_schema' AND has_schema_privilege(oid, 'CREATE')
        ORDER BY 1
    """)
    if creatable:
        problems.append(f"스키마 CREATE 권한 있음: {[row[0] for row in creatable]}")
    for table in SELECT_TABLES:
        if not _fetch(cursor, "SELECT has_table_privilege(%s, 'SELECT')", (f"public.{table}",))[0][0]:
            problems.append(f"{table} SELECT 권한 없음")
    for table, columns in INSERT_COLUMNS.items():
        rows = _fetch(cursor, """
            SELECT a.attname, has_column_privilege(a.attrelid, a.attnum, 'INSERT')
            FROM pg_catalog.pg_attribute AS a
            WHERE a.attrelid = to_regclass(%s) AND a.attnum > 0 AND NOT a.attisdropped
        """, (f"public.{table}",))
        granted = {name for name, allowed in rows if allowed}
        missing = sorted(set(columns) - granted)
        extra = sorted(granted - set(columns))
        if missing:
            problems.append(f"{table} INSERT 권한 없는 적재 컬럼: {missing}")
        if extra:
            problems.append(f"{table} 적재에 쓰지 않는 컬럼 INSERT 권한: {extra}")
    privileges = ", ".join(WRITE_PRIVILEGES)
    writable = _fetch(cursor, """
        SELECT n.nspname || '.' || c.relname
        FROM pg_catalog.pg_class AS c JOIN pg_catalog.pg_namespace AS n ON n.oid = c.relnamespace
        WHERE c.relkind IN ('r', 'p', 'v', 'm', 'f')
          AND n.nspname NOT LIKE 'pg\\_%%' AND n.nspname <> 'information_schema'
          AND CASE WHEN c.relkind IN ('r', 'p', 'v', 'm', 'f') THEN
                   has_table_privilege(c.oid, %s)
                   OR has_any_column_privilege(c.oid, 'UPDATE')
                   OR (has_any_column_privilege(c.oid, 'INSERT') AND (n.nspname, c.relname)
                       NOT IN (('public', 'restaurants'), ('public', 'restaurant_import_runs')))
               ELSE false END
        ORDER BY 1
    """, (privileges,))
    if writable:
        problems.append(f"적재 외 쓰기 권한이 있는 표: {[row[0] for row in writable[:20]]}"
                        + (f" 외 {len(writable) - 20}개" if len(writable) > 20 else ""))
    sequences = _fetch(cursor, """
        SELECT n.nspname || '.' || c.relname
        FROM pg_catalog.pg_class AS c JOIN pg_catalog.pg_namespace AS n ON n.oid = c.relnamespace
        WHERE n.nspname NOT LIKE 'pg\\_%'
          AND CASE WHEN c.relkind = 'S' THEN has_sequence_privilege(c.oid, 'UPDATE') ELSE false END
        ORDER BY 1
    """)
    if sequences:
        problems.append(f"시퀀스 UPDATE(setval) 권한 있음: {[row[0] for row in sequences[:20]]}")
    return problems


def schema_problems(cursor):
    """최종 071 구조. 권한으로 걸러지는 information_schema 대신 pg_catalog로 확인한다 (schema_check 판정 재사용)."""
    problems = []
    tables = {table for table in RESTAURANT_TABLES
              if _fetch(cursor, "SELECT to_regclass(%s)", (f"public.{table}",))[0][0] is not None}
    problems += [f"{table} 테이블 없음 (071 미적용)" for table in RESTAURANT_TABLES if table not in tables]
    if problems:
        return problems
    needed = {*RESTAURANT_IMPORT_COLUMNS, *(("restaurants", column) for column in COLUMNS)}
    present = set(_fetch(cursor, """
        SELECT c.relname, a.attname FROM pg_catalog.pg_attribute AS a
        JOIN pg_catalog.pg_class AS c ON c.oid = a.attrelid
        WHERE a.attrelid IN (to_regclass('public.restaurants'), to_regclass('public.restaurant_import_runs'))
          AND a.attnum > 0 AND NOT a.attisdropped
    """))
    problems += [f"{table}.{column} 컬럼 없음" for table, column in sorted(needed - present)]
    if not _has_restaurant_source_key(cursor):
        problems.append("restaurants 출처 복합 키(source_kind, source_record_id) 누락 또는 불일치")
    if not _has_restaurant_import_keys(cursor):
        problems.append("restaurant_import_runs 파일 키·스냅샷 키·적재 모드 제약·INITIAL 부분 UNIQUE 인덱스 누락 (이전 071?)")
    if not _has_restaurant_visible_distance_check(cursor):
        problems.append("restaurants 공개 거리 제약(ck_restaurants_visible_distance) 누락")
    foreign_key = _fetch(cursor, """
        SELECT count(*) FROM pg_catalog.pg_constraint AS c
        JOIN pg_catalog.pg_attribute AS a ON a.attrelid = c.conrelid AND a.attname = 'category_code'
        JOIN pg_catalog.pg_attribute AS r ON r.attrelid = c.confrelid AND r.attname = 'category_code'
        WHERE c.conrelid = to_regclass('public.restaurants') AND c.contype = 'f' AND c.convalidated
          AND c.confrelid = to_regclass('public.restaurant_categories')
          AND c.conkey = ARRAY[a.attnum] AND c.confkey = ARRAY[r.attnum]
    """)[0][0]
    if not foreign_key:
        problems.append("restaurants.category_code 외래키 누락")
    if not _fetch(cursor, "SELECT has_table_privilege('public.restaurant_categories', 'SELECT')")[0][0]:
        problems.append("필수 음식 종류를 확인할 수 없음 (restaurant_categories SELECT 권한 없음)")
        return problems
    categories = _fetch(cursor, "SELECT count(*) FROM public.restaurant_categories WHERE category_code = ANY(%s)",
                        (list(CATEGORY_CODES.values()),))[0][0]
    if categories != len(CATEGORY_CODES):
        problems.append(f"필수 음식 종류 {len(CATEGORY_CODES)}종 중 {categories}종만 있음")
    return problems


def source_state(cursor, kind):
    """Read-only state of one source: recorded runs (file, manifest, approved-ID and package digests; the package
    digest is None for a run that parsed the source file) and
    a digest of the stored source_record_ids in the same form as Approval.history()["approved_ids_sha256"]."""
    recorded = [dict(zip(("import_mode", "source_sha256", "manifest_sha256", "approved_ids_sha256", "package_sha256",
                          "inserted", "applied_at"), row, strict=True))
                for row in _fetch(cursor, """
                    SELECT import_mode, source_sha256, result_counts #>> '{approval,manifest_sha256}',
                           result_counts #>> '{approval,approved_ids_sha256}', result_counts #>> '{package,sha256}',
                           (result_counts ->> 'inserted')::int, to_char(applied_at, 'YYYY-MM-DD HH24:MI:SS')
                    FROM public.restaurant_import_runs WHERE source_kind = %s ORDER BY applied_at
                """, (kind,))]
    stored = [row[0] for row in _fetch(cursor, "SELECT source_record_id FROM public.restaurants "
                                               "WHERE source_kind = %s ORDER BY 1", (kind,))]
    digest = hashlib.sha256("\n".join(sorted(stored)).encode("utf-8")).hexdigest() if stored else None
    return {"runs": dict(Counter(run["import_mode"] for run in recorded)), "restaurants": len(stored),
            "recorded": recorded, "stored_ids_sha256": digest}


def check_production_database(connection, kind):
    """읽기 전용 트랜잭션으로 역할·권한·스키마를 검사하고 되돌린다. 문제가 하나라도 있으면 ProductionCheckFailed."""
    try:
        with connection.cursor() as cursor:
            cursor.execute("SET TRANSACTION READ ONLY")
            schema = schema_problems(cursor)
            tables_missing = any("테이블 없음" in problem for problem in schema)
            # 표가 없으면 표 단위 권한은 판정할 수 없다 (071 적용 뒤 권한 SQL을 다시 실행해야 한다)
            problems = role_problems(cursor) + ([] if tables_missing else privilege_problems(cursor)) + schema
            state = source_state(cursor, kind) if not problems else None
    finally:
        connection.rollback()
    if problems:
        raise ProductionCheckFailed(problems)
    return {"role": "ok", "privileges": "ok", "schema_071": "ok", "source_state": state}
