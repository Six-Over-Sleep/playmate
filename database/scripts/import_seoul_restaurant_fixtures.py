"""Apply prepared Seoul license fixtures to a dedicated local test database.

The public-file CLI lives in prepare_restaurants (DB-free) and import_seoul_restaurants (reviewed real files,
stage 8). apply_fixture is the only entry point here: it validates the fixture, the supplier snapshot time and
the target database before connecting, then runs the shared transaction in restaurant_import_core. This module
only writes reserved synthetic keys; it has no approval manifest and no option to bypass these checks.
Row and file policies are documented in restaurant_import_core.
"""

import re
from datetime import datetime

from database.scripts.import_restaurants import (
    ApplyRefused,
    ImportAborted,  # noqa: F401  (re-exported for callers and tests)
    connect_local_test_db,
    local_connection_params,
    require_local_test_db_url,
)
from database.scripts.prepare_restaurants import make_transformer, prepare_row
from database.scripts.restaurant_import_core import (  # noqa: F401  (re-exported for callers and tests)
    BATCH_SIZE,
    COLUMNS,
    CONTENT,
    KEY,
    LOCATION,
    SHA256,
    VERSION,
    ImportConflict,
    apply_quarantine,
    apply_transaction,
    check_snapshot,
    content_hash,
    lock_existing,
    quarantine_decision,
    select_changes,
    validate_source,
    write_changes,
    write_hides,
)

FIXTURE_ID = re.compile(r"PM-SEOUL-FIXTURE-[0-9]{10}")
FIXTURE_DATABASE = re.compile(r"restaurant_073_test_[0-9a-f]{8}")


def validate_fixture(source, collected_at, snapshot_at, batch_size):
    try:
        validate_source(source)
    except ApplyRefused as error:
        raise ApplyRefused(f"invalid fixture: {error}") from None
    if any(not FIXTURE_ID.fullmatch(key) for key in (*source.rows, *source.held_keys)):
        raise ApplyRefused("only reserved synthetic Seoul fixture IDs may be written")
    if not isinstance(collected_at, datetime) or collected_at.tzinfo is not None:
        raise ApplyRefused("fixture timestamps must be local naive datetimes")
    # Parsing and dry-run may leave the supplier time unknown; applying a file may not (no NULL history).
    if snapshot_at is None:
        raise ApplyRefused("supplier snapshot time is required to apply a file")
    if not isinstance(snapshot_at, datetime) or snapshot_at.tzinfo is not None:
        raise ApplyRefused("fixture timestamps must be local naive datetimes")
    if not 1 <= batch_size <= BATCH_SIZE:
        raise ApplyRefused("invalid batch size")


def _apply_transaction(cursor, source, prepared_rows, *, collected_at, snapshot_at, publish_fixture, batch_size):
    """Internal: callers must go through apply_fixture for all pre-checks."""
    return apply_transaction(cursor, source, prepared_rows, collected_at=collected_at, snapshot_at=snapshot_at,
                             publish_new=publish_fixture, batch_size=batch_size)


def apply_fixture(source, *, collected_at, snapshot_at, publish_fixture=False, batch_size=BATCH_SIZE,
                  transformer=None, environ=None):
    """Write reserved fixture rows using the same transaction as their successful file history."""
    validate_fixture(source, collected_at, snapshot_at, batch_size)
    url = require_local_test_db_url(environ)
    target = local_connection_params(url)
    if not FIXTURE_DATABASE.fullmatch(target["dbname"]) or (
            target["hostaddr"], target["port"]) != ("127.0.0.1", "55432"):
        raise ApplyRefused("a dedicated 7-3 test database on 127.0.0.1:55432 is required")
    transformer = transformer if transformer is not None else make_transformer()
    prepared = [prepare_row(source.rows[key], transformer) for key in sorted(source.rows)]
    connection = connect_local_test_db(url)
    try:
        with connection, connection.cursor() as cursor:
            return _apply_transaction(cursor, source, prepared, collected_at=collected_at,
                                      snapshot_at=snapshot_at, publish_fixture=publish_fixture,
                                      batch_size=batch_size)
    finally:
        connection.close()
