"""Apply prepared Seoul license fixtures to a dedicated local test database.

The public-file CLI lives in prepare_restaurants and has no database path. apply_fixture is the only supported
entry point here: it validates the fixture, the supplier snapshot time and the target database before
connecting. The underscore helpers assume those checks already ran and must not be called directly with an
arbitrary cursor. A real operational loader needs its own reviewed entry point (stage 8); this module only
writes reserved synthetic keys.

File policy: a supplier snapshot time is required for every applied file. The same source and SHA-256 is a
replay only when the recorded snapshot time matches; a different snapshot time for the same bytes is refused.
Row policy: the 최종수정일자 of a valid row decides staleness. Quarantined records never overwrite stored
fields; they can only hide a public restaurant (see quarantine_decision). Hidden rows are never re-published
automatically. Every automatic hide or quarantine decision on a stored restaurant is listed with its internal
restaurant_id in result_counts["review"].
"""

import hashlib
import json
import re
from collections import Counter
from datetime import datetime
from itertools import batched

from database.scripts.import_restaurants import (
    ApplyRefused,
    ImportAborted,
    _acquire_lock,
    _check_schema,
    connect_local_test_db,
    local_connection_params,
    require_local_test_db_url,
)
from database.scripts.prepare_restaurants import SOURCE_KINDS, make_transformer, prepare_row

FIXTURE_ID = re.compile(r"PM-SEOUL-FIXTURE-[0-9]{10}")
FIXTURE_DATABASE = re.compile(r"restaurant_073_test_[0-9a-f]{8}")
SHA256 = re.compile(r"[0-9a-f]{64}")
BATCH_SIZE = 500
KEY = ("source_kind", "source_record_id")
LOCATION = ("latitude", "longitude", "distance_m", "walk_minutes")
# category_code follows the latest valid license row (no manual category feature in the MVP).
CONTENT = (
    "category_code", "name", "road_address", "lot_address", *LOCATION, "business_status", "verification_result",
    "closed_date", "source_status_code", "source_detail_status_code", "visibility",
)
VERSION = ("source_modified_at", "source_updated_at", "source_snapshot_at",
           "source_collected_at", "source_content_sha256")
COLUMNS = (*KEY, *CONTENT, *VERSION)


def validate_fixture(source, collected_at, snapshot_at, batch_size):
    if source.source_kind not in SOURCE_KINDS or not SHA256.fullmatch(source.sha256):
        raise ApplyRefused("invalid fixture source or hash")
    if (not source.counts["raw_rows"] or source.counts["unidentified_rows"]
            or not (source.rows or source.held_keys) or source.rows.keys() & source.held_keys.keys()):
        raise ApplyRefused("empty or unidentified fixture records")
    if any(not FIXTURE_ID.fullmatch(key) for key in (*source.rows, *source.held_keys)):
        raise ApplyRefused("only reserved synthetic Seoul fixture IDs may be written")
    if any((row.source_kind, row.source_record_id) != (source.source_kind, key)
           for key, row in source.rows.items()):
        raise ApplyRefused("fixture key does not match the parsed record")
    if not isinstance(collected_at, datetime) or collected_at.tzinfo is not None:
        raise ApplyRefused("fixture timestamps must be local naive datetimes")
    # Parsing and dry-run may leave the supplier time unknown; applying a file may not (no NULL history).
    if snapshot_at is None:
        raise ApplyRefused("supplier snapshot time is required to apply a file")
    if not isinstance(snapshot_at, datetime) or snapshot_at.tzinfo is not None:
        raise ApplyRefused("fixture timestamps must be local naive datetimes")
    if not 1 <= batch_size <= BATCH_SIZE:
        raise ApplyRefused("invalid batch size")


def content_hash(row):
    payload = json.dumps(row.content(), ensure_ascii=True, separators=(",", ":"), default=str, allow_nan=False)
    return hashlib.sha256(payload.encode("ascii")).hexdigest()


def check_snapshot(cursor, kind, digest, snapshot_at):
    """Return False for a replay of the same file, True for a new file that may be applied."""
    cursor.execute("""
        SELECT source_snapshot_at FROM public.restaurant_import_runs
        WHERE source_kind = %s AND source_sha256 = %s
    """, (kind, digest))
    recorded = cursor.fetchone()
    if recorded is not None:
        if recorded[0] != snapshot_at:
            raise ImportAborted("same file hash was recorded with a different supplier snapshot time")
        return False
    cursor.execute("""
        SELECT count(*) FILTER (WHERE source_snapshot_at IS NULL), max(source_snapshot_at)
        FROM public.restaurant_import_runs WHERE source_kind = %s
    """, (kind,))
    unknown, latest = cursor.fetchone()
    if unknown:
        raise ImportAborted("history has an unknown supplier snapshot time; operator review required")
    if latest is not None and snapshot_at <= latest:
        raise ImportAborted("older or conflicting supplier snapshot")
    return True


def lock_existing(cursor, source, batch_size):
    cursor.execute("SELECT source_record_id FROM public.restaurants WHERE source_kind = %s", (source.source_kind,))
    stored_keys = {row[0] for row in cursor.fetchall()}
    provided_keys = source.rows.keys() | source.held_keys.keys()
    existing = {}
    for keys in batched(sorted(stored_keys & provided_keys), batch_size):
        cursor.execute(f"""
            SELECT restaurant_id, {', '.join(COLUMNS)} FROM public.restaurants
            WHERE source_kind = %s AND source_record_id = ANY(%s)
            ORDER BY source_record_id FOR UPDATE
        """, (source.source_kind, list(keys)))
        for values in cursor.fetchall():
            current = dict(zip(("restaurant_id", *COLUMNS), values, strict=True))
            existing[current["source_record_id"]] = current
    return existing, len(stored_keys - provided_keys)


def quarantine_decision(records, current):
    """Decide what quarantined evidence may do to a stored restaurant: ("hide" | "keep", reason).

    newer than the stored version             -> hide (stored fields are never overwritten)
    unknown version with readable closure      -> hide
    unknown version without closure evidence   -> keep
    same version with closure evidence while the stored row is not CLOSED -> abort the file (like any
        same-version conflict between valid rows; neither side is chosen automatically)
    same version otherwise                     -> keep
    older                                      -> keep
    """
    stored = current["source_modified_at"]
    known = [r for r in records if r.modified_at is not None and stored is not None]
    unknown = [r for r in records if r.modified_at is None or stored is None]
    if any(r.modified_at > stored for r in known):
        return "hide", "newer_quarantine"
    equal = [r for r in known if r.modified_at == stored]
    if any(r.closure_evidence for r in equal) and current["business_status"] != "CLOSED":
        raise ImportAborted("same row version has conflicting closure evidence in quarantined data")
    if any(r.closure_evidence for r in unknown):
        return "hide", "closure_without_version"
    if unknown:
        return "keep", "unknown_version_quarantine"
    if equal:
        return "keep", "same_version_quarantine"
    return "keep", "stale_quarantine"


def _review(review, current, reason, hidden):
    action = "hidden" if hidden else ("already_hidden" if current["visibility"] == "HIDDEN" else "unchanged")
    review.append({"restaurant_id": current["restaurant_id"], "source_record_id": current["source_record_id"],
                   "reason": reason, "action": action})


def select_changes(prepared_rows, existing, counts, review, hides, *, collected_at, snapshot_at, publish_fixture):
    inserts, updates = [], []
    for prepared in prepared_rows:
        row = prepared.license
        current = existing.get(row.source_record_id)
        if current is None and not prepared.initial_candidate:
            counts["ineligible_new"] += 1
            continue
        modified_at = row.source_modified_at
        if current is not None and (modified_at is None or current["source_modified_at"] is None):
            # The row version cannot be compared. A readable closure still hides a public restaurant,
            # but the stored status and version are not overwritten.
            counts["unknown_row_version"] += 1
            closure = row.business_status == "CLOSED"
            hidden = closure and current["visibility"] == "VISIBLE"
            if hidden:
                hides.append(current["source_record_id"])
                counts["hidden_by_unversioned_closure"] += 1
            _review(review, current, "closure_without_version" if closure else "unknown_row_version", hidden)
            continue
        if modified_at is None:
            counts["unknown_row_version"] += 1
            continue
        fingerprint = content_hash(row)
        if current is not None:
            if modified_at < current["source_modified_at"]:
                counts["stale_rows"] += 1
                continue
            if modified_at == current["source_modified_at"]:
                if fingerprint != current["source_content_sha256"]:
                    raise ImportAborted("same row version has conflicting or unverified content")
                counts["unchanged_rows"] += 1
                continue
        values = prepared.fields_for_storage(collected_at=collected_at, snapshot_at=snapshot_at)
        values["source_content_sha256"] = fingerprint
        if current is None:
            if publish_fixture:
                values["visibility"] = "VISIBLE"
            inserts.append(tuple(values[column] for column in COLUMNS))
            counts["inserted"] += 1
            continue
        for column in (*LOCATION, "road_address", "lot_address"):
            if values[column] is None:
                values[column] = current[column]
        if prepared.initial_candidate and current["business_status"] == "LICENSE_ACTIVE":
            values["visibility"] = current["visibility"]
        if current["visibility"] == "VISIBLE" and values["visibility"] == "HIDDEN":
            reason = "hidden_by_closure" if row.business_status == "CLOSED" else "hidden_by_policy"
            counts[reason] += 1
            _review(review, current, reason.removeprefix("hidden_by_"), True)
        changed = any(values[column] != current[column] for column in CONTENT)
        counts["updated" if changed else "refreshed"] += 1
        updates.append(tuple(values[column] for column in COLUMNS))
    return inserts, updates


def apply_quarantine(source, existing, counts, review, hides):
    for key in sorted(source.held_keys):
        current = existing.get(key)
        if current is None:
            counts["quarantined_keys_not_stored"] += 1
            continue
        action, reason = quarantine_decision(source.held_records.get(key, ()), current)
        hidden = action == "hide" and current["visibility"] == "VISIBLE"
        if hidden:
            hides.append(key)
            counts["hidden_by_quarantine"] += 1
        _review(review, current, reason, hidden)


def write_changes(cursor, inserts, updates, batch_size):
    from psycopg2.extras import execute_values

    insert = f"INSERT INTO public.restaurants AS target ({', '.join(COLUMNS)}) VALUES %s"
    key = "ON CONFLICT (source_kind, source_record_id)"
    assignments = ", ".join(f"{column} = EXCLUDED.{column}" for column in (*CONTENT, *VERSION))
    before = ", ".join(f"target.{column}" for column in CONTENT)
    after = ", ".join(f"EXCLUDED.{column}" for column in CONTENT)
    update = f"""
        {insert} {key} DO UPDATE SET {assignments},
          updated_at = CASE WHEN ROW({before}) IS DISTINCT FROM ROW({after})
                            THEN CURRENT_TIMESTAMP ELSE target.updated_at END
        WHERE target.source_modified_at < EXCLUDED.source_modified_at
    """
    for statement, rows in ((f"{insert} {key} DO NOTHING", inserts), (update, updates)):
        for batch in batched(rows, batch_size):
            execute_values(cursor, statement, batch, page_size=batch_size)
            if cursor.rowcount != len(batch):
                raise ImportAborted("write count changed during apply")


def write_hides(cursor, kind, keys, batch_size):
    """Visibility-only hides: quarantine and unversioned closure never touch stored source fields."""
    for batch in batched(sorted(keys), batch_size):
        cursor.execute("""
            UPDATE public.restaurants SET visibility = 'HIDDEN', updated_at = CURRENT_TIMESTAMP
            WHERE source_kind = %s AND source_record_id = ANY(%s) AND visibility = 'VISIBLE'
        """, (kind, list(batch)))
        if cursor.rowcount != len(batch):
            raise ImportAborted("hide count changed during apply")


def _apply_transaction(cursor, source, prepared_rows, *, collected_at, snapshot_at, publish_fixture, batch_size):
    """Internal: callers must go through apply_fixture (or a reviewed equivalent) for all pre-checks."""
    from psycopg2.extras import Json

    _acquire_lock(cursor)
    _check_schema(cursor)
    if not check_snapshot(cursor, source.source_kind, source.sha256, snapshot_at):
        return {"duplicate_file": 1}
    existing, missing = lock_existing(cursor, source, batch_size)
    counts = Counter(missing_from_file=missing, quarantined_keys=len(source.held_keys))
    if source.superseded_quarantine:
        counts["superseded_quarantine_rows"] = sum(source.superseded_quarantine.values())
    review, hides = [], []
    apply_quarantine(source, existing, counts, review, hides)
    inserts, updates = select_changes(
        prepared_rows, existing, counts, review, hides, collected_at=collected_at,
        snapshot_at=snapshot_at, publish_fixture=publish_fixture,
    )
    write_changes(cursor, inserts, updates, batch_size)
    write_hides(cursor, source.source_kind, hides, batch_size)
    review.sort(key=lambda item: (item["source_record_id"], item["reason"]))
    result = {**counts, "review": review} if review else dict(counts)
    cursor.execute("""
        INSERT INTO public.restaurant_import_runs
            (source_kind, source_sha256, source_snapshot_at, source_collected_at, input_rows, result_counts)
        VALUES (%s, %s, %s, %s, %s, %s)
    """, (source.source_kind, source.sha256, snapshot_at, collected_at, source.counts["raw_rows"], Json(result)))
    return result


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
