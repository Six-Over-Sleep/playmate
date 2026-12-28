"""익명 쪽지 Discord DM 알림 후보 등록(#250)의 기능 플래그와 079 스키마 준비 상태.

- PLAYMATE_ANONYMOUS_MESSAGE_DM_ENABLED: 기본 OFF. true 계열 값일 때만 ON이다.
  값이 잘못되면 OFF로 보고 경고를 한 번만 남긴다(값 자체는 로그에 남기지 않는다). 기동을 막지 않는다.
- 플래그는 호출할 때마다 읽는다(recruit_config와 같은 방식). OFF이면 이 모듈은 DB에 접근하지 않는다.
- 079 준비 상태는 프로세스마다 처음 한 번만 카탈로그로 확인하고 결과를 기억한다(조회 오류는 기억하지 않는다).
  079를 적용하기 전에 플래그를 켰다면 알림만 꺼진 상태로 동작하며, 079 적용 후에는 백엔드를 재시작해야 한다.
  079를 rollback한 뒤에도 백엔드를 재시작해야 한다(그 전까지는 쪽지마다 schema 경고 후 알림만 건너뛴다).
"""

import sys

# app.core.* / backend.app.core.* 두 경로로 import해도 준비 상태 기억값을 하나로 공유한다(db_connect와 같은 방식).
sys.modules["backend.app.core.anonymous_message_dm"] = sys.modules[__name__]
sys.modules["app.core.anonymous_message_dm"] = sys.modules[__name__]

import logging
import os
from threading import Lock

logger = logging.getLogger(__name__)

FLAG_ENV = "PLAYMATE_ANONYMOUS_MESSAGE_DM_ENABLED"
_TRUE_VALUES = frozenset({"1", "true", "yes", "on"})
_FALSE_VALUES = frozenset({"", "0", "false", "no", "off"})

_lock = Lock()
_invalid_flag_warned = False
_schema_ready: bool | None = None  # None: 아직 확인 안 함

# 제약조건 정의 비교용 정규화: 형변환(::text, ::character varying, ::text[]) → 공백 → 식별자 하나만 감싼 괄호
# → 문자열 리터럴 하나만 감싼 괄호 → ((ARRAY[...]))의 이중 괄호 순으로 정리한다.
# 컬럼이 varchar(022), text, varchar에서 text로 바꾼 경우 모두 같은 문자열이 되고, AND/OR 묶음 괄호는 남는다.
# pg_get_constraintdef의 출력 형식에 기대므로 PostgreSQL 주 버전이 바뀌면 다시 확인한다(PG 18.6에서 확인).
_NORMALIZED_CONSTRAINT_DEF = r"""
    pg_catalog.regexp_replace(pg_catalog.regexp_replace(pg_catalog.regexp_replace(
    pg_catalog.regexp_replace(pg_catalog.regexp_replace(
        pg_catalog.pg_get_constraintdef(c.oid),
        '::[a-z][a-z ]*(\[\])?', '', 'g'),
        '[[:space:]]+', '', 'g'),
        '\(([a-z_]+)\)', '\1', 'g'),
        '\((''[^'']*'')\)', '\1', 'g'),
        '\(\((ARRAY\[[^]]*\])\)\)', '(\1)', 'g')
"""
EXPECTED_TYPE_CHECK = "CHECK((notification_type=ANY(ARRAY['COMMENT','REPLY','REACTION','ANONYMOUS_MESSAGE'])))"
EXPECTED_TARGET_CHECK = (
    "CHECK((((notification_type='ANONYMOUS_MESSAGE')AND(message_idISNOTNULL)AND(post_idISNULL)"
    "AND(comment_idISNULL))OR((notification_type<>'ANONYMOUS_MESSAGE')AND(message_idISNULL))))"
)

# 079가 만든 구조를 이름이 아니라 정의로 확인한다. 079 마이그레이션의 전체 검증을 복제하지 않고,
# writer가 기대는 계약만 본다: message_id BIGINT NULL, 유형 CHECK, 유형별 대상 CHECK, 정확한 FK(ON DELETE CASCADE),
# 검증 완료, ON CONFLICT에 쓸 수 있는 유효한 부분 UNIQUE 인덱스.
# 읽기 전용(카탈로그 SELECT만), TEMP 테이블·DDL 권한 불필요. 079 이전 DB에서도 to_regclass 덕분에 오류 없이 FALSE.
# 매개변수: (EXPECTED_TYPE_CHECK, EXPECTED_TARGET_CHECK)
SCHEMA_READY_SQL = r"""
SELECT (
    EXISTS (
        SELECT 1 FROM pg_catalog.pg_attribute AS a
        WHERE a.attrelid = pg_catalog.to_regclass('public.notifications')
          AND a.attname = 'message_id' AND NOT a.attisdropped
          AND a.atttypid = 'pg_catalog.int8'::pg_catalog.regtype AND NOT a.attnotnull
    )
    AND EXISTS (
        SELECT 1 FROM pg_catalog.pg_constraint AS c
        WHERE c.conrelid = pg_catalog.to_regclass('public.notifications')
          AND c.conname = 'chk_notifications_type' AND c.contype = 'c' AND c.convalidated
          AND """ + _NORMALIZED_CONSTRAINT_DEF + r""" = %s
    )
    AND EXISTS (
        SELECT 1 FROM pg_catalog.pg_constraint AS c
        WHERE c.conrelid = pg_catalog.to_regclass('public.notifications')
          AND c.conname = 'chk_notifications_message_target' AND c.contype = 'c' AND c.convalidated
          AND """ + _NORMALIZED_CONSTRAINT_DEF + r""" = %s
    )
    AND EXISTS (
        SELECT 1 FROM pg_catalog.pg_constraint AS c
        JOIN pg_catalog.pg_attribute AS source
          ON source.attrelid = c.conrelid AND source.attname = 'message_id' AND NOT source.attisdropped
        JOIN pg_catalog.pg_attribute AS target
          ON target.attrelid = c.confrelid AND target.attname = 'message_id' AND NOT target.attisdropped
        WHERE c.conrelid = pg_catalog.to_regclass('public.notifications')
          AND c.confrelid = pg_catalog.to_regclass('public.anonymous_messages')
          AND c.contype = 'f' AND c.convalidated
          AND c.conkey = ARRAY[source.attnum] AND c.confkey = ARRAY[target.attnum]
          AND c.confdeltype = 'c'
    )
    AND EXISTS (
        SELECT 1 FROM pg_catalog.pg_index AS i
        JOIN pg_catalog.pg_class AS ic ON ic.oid = i.indexrelid
        WHERE i.indrelid = pg_catalog.to_regclass('public.notifications')
          AND ic.relname = 'uq_notifications_anonymous_message'
          AND i.indisunique AND i.indisvalid AND i.indisready AND i.indimmediate
          AND i.indnatts = 1 AND i.indnkeyatts = 1 AND i.indexprs IS NULL
          AND pg_catalog.pg_get_indexdef(i.indexrelid, 1, true) = 'message_id'
          AND pg_catalog.regexp_replace(pg_catalog.lower(pg_catalog.pg_get_expr(i.indpred, i.indrelid)),
                                        '[()[:space:]]', '', 'g') = 'message_idisnotnull'
    )
) AS ready
"""


def anonymous_message_dm_enabled() -> bool:
    """플래그 값. 없음·false 계열 → False, true 계열 → True, 그 밖의 값 → False(경고 1회)."""
    global _invalid_flag_warned
    raw = os.getenv(FLAG_ENV)
    if raw is None:
        return False
    value = raw.strip().lower()
    if value in _TRUE_VALUES:
        return True
    if value not in _FALSE_VALUES and not _invalid_flag_warned:
        _invalid_flag_warned = True
        logger.warning("%s 값이 올바르지 않아 익명 쪽지 DM 알림을 끈 상태로 동작합니다.", FLAG_ENV)
    return False


def _first_value(row):
    if row is None:
        return None
    return row["ready"] if isinstance(row, dict) else row[0]


def query_schema_ready(cursor) -> bool:
    """079 구조가 정확히 준비됐는지 카탈로그로 확인한다. 기억하지 않는다(배포 검사용).

    SQL 오류는 그대로 올린다. 호출자가 일시 오류를 False로 기억하지 않도록 결과가 나왔을 때만 remember한다.
    """
    cursor.execute(SCHEMA_READY_SQL, (EXPECTED_TYPE_CHECK, EXPECTED_TARGET_CHECK))
    return bool(_first_value(cursor.fetchone()))


def cached_schema_ready() -> bool | None:
    """이미 확인한 준비 상태. 아직 확인하지 않았으면 None."""
    return _schema_ready


def remember_schema_ready(ready: bool) -> None:
    """처음 확인한 결과를 기억한다. 준비되지 않았으면 경고를 한 번만 남긴다."""
    global _schema_ready
    with _lock:
        if _schema_ready is not None:
            return
        _schema_ready = ready
    if not ready:
        logger.warning(
            "079 익명 쪽지 알림 스키마가 없거나 다릅니다. 쪽지는 그대로 동작하고 DM 알림 후보만 등록하지 않습니다"
            "(079 적용 후 백엔드 재시작 필요)."
        )


def reset_for_tests() -> None:
    """테스트 전용: 기억한 준비 상태와 경고 기록을 지운다."""
    global _schema_ready, _invalid_flag_warned
    with _lock:
        _schema_ready = None
        _invalid_flag_warned = False
