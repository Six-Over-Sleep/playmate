"""Shared transaction core for Seoul license imports (synthetic fixtures and reviewed real files).

Only two entry points may call apply_transaction, after all of their own checks ran before connecting:
- import_seoul_restaurant_fixtures.apply_fixture: reserved synthetic keys on a dedicated 7-3 test database.
- import_seoul_restaurants.write_reviewed: a real-file approval manifest (stage 8), called by apply_reviewed for the
  local rehearsal target and by apply_production (stage 9, INITIAL only) after the production target, loader role,
  privileges and final 071 were checked on the open connection (restaurant_import_production). For production the
  rows may come from a verified refined package (stage 12, restaurant_package) instead of the parsed source file;
  the INITIAL transaction is the same and result_counts["package"] records the package hash.
Functions here assume those checks already ran and must not be called with an arbitrary cursor.

File policy (restaurant_import_runs.import_mode):
- SNAPSHOT (apply_transaction): a supplier snapshot time is required. The same source and SHA-256 is a replay
  only when the recorded snapshot time (and approval manifest, if any) match; otherwise it is refused.
- INITIAL (apply_initial_transaction): no supplier snapshot time is known. Allowed only for a source kind with no
  restaurants and no history, checked after taking the import lock in the same transaction. It only INSERTs
  approved candidates (no ON CONFLICT), and the history row keeps source_snapshot_at NULL. Every later file for
  that source kind is refused (also files with a supplier snapshot time) until a baseline procedure is approved;
  an INITIAL history row is never treated as "the oldest snapshot".
Row policy: the 최종수정일자 of a valid row decides staleness. Quarantined records never overwrite stored
fields; they can only hide a public restaurant (see quarantine_decision). Hidden rows are never re-published
automatically. Every automatic hide or quarantine decision on a stored restaurant is listed with its internal
restaurant_id in result_counts["review"]. Conflicts that abort a file are collected per key (ImportConflict)
so the operator can inspect them even though the transaction and its history roll back.
"""

import hashlib
import json
import re
from collections import Counter
from itertools import batched

from database.scripts.import_restaurants import ApplyRefused, ImportAborted, _acquire_lock, _check_schema
from database.scripts.prepare_restaurants import SOURCE_KINDS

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
CONFLICT_MESSAGES = {
    "same_version_content_conflict": "same row version has conflicting or unverified content",
    "same_version_closure_conflict": "same row version has conflicting closure evidence in quarantined data",
}


class ImportConflict(ImportAborted):
    """Row-level conflicts that abort the whole file. conflicts: sorted dicts without row content."""

    def __init__(self, conflicts):
        self.conflicts = sorted(conflicts, key=lambda item: (item["source_record_id"], item["reason"]))
        reasons = sorted({item["reason"] for item in self.conflicts})
        super().__init__("; ".join(CONFLICT_MESSAGES[reason] for reason in reasons))


def validate_source(source):
    """Identity checks shared by every applied file (done before connecting)."""
    if source.source_kind not in SOURCE_KINDS or not SHA256.fullmatch(source.sha256):
        raise ApplyRefused("invalid source kind or hash")
    if (not source.counts["raw_rows"] or source.counts["unidentified_rows"]
            or not (source.rows or source.held_keys) or source.rows.keys() & source.held_keys.keys()):
        raise ApplyRefused("empty or unidentified source records")
    if any((row.source_kind, row.source_record_id) != (source.source_kind, key)
           for key, row in source.rows.items()):
        raise ApplyRefused("source key does not match the parsed record")


def content_hash(row):
    payload = json.dumps(row.content(), ensure_ascii=True, separators=(",", ":"), default=str, allow_nan=False)
    return hashlib.sha256(payload.encode("ascii")).hexdigest()


INITIAL_BLOCKS = ("{kind} has an INITIAL load without a confirmed supplier baseline; follow-up loads are blocked "
                  "until a baseline procedure is approved")


def check_snapshot(cursor, kind, digest, snapshot_at, approval_sha256=None):
    """SNAPSHOT mode. Return False for a replay of the same file, True for a new file that may be applied."""
    cursor.execute("""
        SELECT count(*) FILTER (WHERE import_mode = 'INITIAL' OR source_snapshot_at IS NULL)
        FROM public.restaurant_import_runs WHERE source_kind = %s
    """, (kind,))
    if cursor.fetchone()[0]:
        raise ImportAborted(INITIAL_BLOCKS.format(kind=kind))
    cursor.execute("""
        SELECT source_snapshot_at, result_counts #>> '{approval,manifest_sha256}'
        FROM public.restaurant_import_runs
        WHERE source_kind = %s AND source_sha256 = %s
    """, (kind, digest))
    recorded = cursor.fetchone()
    if recorded is not None:
        if recorded[0] != snapshot_at:
            raise ImportAborted("same file hash was recorded with a different supplier snapshot time")
        if recorded[1] != approval_sha256:
            raise ImportAborted("same file hash was recorded with a different approval manifest")
        return False
    cursor.execute("SELECT max(source_snapshot_at) FROM public.restaurant_import_runs WHERE source_kind = %s",
                   (kind,))
    latest = cursor.fetchone()[0]
    if latest is not None and snapshot_at <= latest:
        raise ImportAborted("older or conflicting supplier snapshot")
    return True


def check_initial(cursor, kind, digest, approval_sha256, package_sha256=None):
    """INITIAL mode, under the import lock. Return False for a replay of the same INITIAL run, True when the
    source kind is empty (no history and no restaurants). Anything else is refused.

    A replay must match the load path too: package_sha256 is the refined package (stage 12) or None for a run
    that parsed the source file itself. The same file and manifest loaded by the other path or by another
    package is refused, never treated as the same load."""
    cursor.execute("""
        SELECT import_mode, source_sha256, result_counts #>> '{approval,manifest_sha256}',
               result_counts #>> '{package,sha256}'
        FROM public.restaurant_import_runs WHERE source_kind = %s
    """, (kind,))
    history = cursor.fetchall()
    if history:
        if history == [("INITIAL", digest, approval_sha256, package_sha256)]:
            return False
        if len(history) == 1 and history[0][:3] == ("INITIAL", digest, approval_sha256):
            raise ImportAborted(f"{kind} was loaded from the same file and manifest by a different load path or "
                                "refined package; it is not replayed as the same load")
        raise ImportAborted(f"initial load needs a source without import history; {kind} already has "
                            f"{len(history)} run(s)")
    cursor.execute("SELECT count(*) FROM public.restaurants WHERE source_kind = %s", (kind,))
    stored = cursor.fetchone()[0]
    if stored:
        raise ImportAborted(f"initial load needs a source without restaurants; {kind} already has {stored}")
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
    """Decide what quarantined evidence may do to a stored restaurant: ("hide" | "keep" | "conflict", reason).

    newer than the stored version             -> hide (stored fields are never overwritten)
    unknown version with readable closure      -> hide
    unknown version without closure evidence   -> keep
    same version with closure evidence while the stored row is not CLOSED -> conflict: abort the file (like any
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
        return "conflict", "same_version_closure_conflict"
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


def _conflict(conflicts, current, reason):
    conflicts.append({"restaurant_id": current["restaurant_id"], "source_record_id": current["source_record_id"],
                      "reason": reason})


def select_changes(prepared_rows, existing, counts, review, hides, conflicts, *, collected_at, snapshot_at,
                   publish_new, approved_keys=None):
    """Plan inserts and updates. approved_keys=None keeps the fixture rule (every new candidate);
    a set limits new registrations to reviewed approvals. Stored rows follow the same policy either way."""
    inserts, updates = [], []
    for prepared in prepared_rows:
        row = prepared.license
        current = existing.get(row.source_record_id)
        if current is None and not prepared.initial_candidate:
            counts["ineligible_new"] += 1
            continue
        if current is None and approved_keys is not None and row.source_record_id not in approved_keys:
            counts["unapproved_new"] += 1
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
                    _conflict(conflicts, current, "same_version_content_conflict")
                    continue
                counts["unchanged_rows"] += 1
                continue
        values = prepared.fields_for_storage(collected_at=collected_at, snapshot_at=snapshot_at)
        values["source_content_sha256"] = fingerprint
        if current is None:
            if publish_new:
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


def apply_quarantine(source, existing, counts, review, hides, conflicts):
    for key in sorted(source.held_keys):
        current = existing.get(key)
        if current is None:
            counts["quarantined_keys_not_stored"] += 1
            continue
        action, reason = quarantine_decision(source.held_records.get(key, ()), current)
        if action == "conflict":
            _conflict(conflicts, current, reason)
            continue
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


def apply_transaction(cursor, source, prepared_rows, *, collected_at, snapshot_at, publish_new, batch_size,
                      approved_keys=None, approval=None):
    """Internal: one transaction for restaurant writes and the successful file history (caller commits).

    approval is the verified manifest summary stored in result_counts["approval"] (real files only).
    """
    _acquire_lock(cursor)
    _check_schema(cursor)
    approval_sha256 = approval["manifest_sha256"] if approval else None
    if not check_snapshot(cursor, source.source_kind, source.sha256, snapshot_at, approval_sha256):
        return {"duplicate_file": 1}
    existing, missing = lock_existing(cursor, source, batch_size)
    counts = Counter(missing_from_file=missing, quarantined_keys=len(source.held_keys))
    if source.superseded_quarantine:
        counts["superseded_quarantine_rows"] = sum(source.superseded_quarantine.values())
    if approved_keys is not None:
        counts["approved_keys"] = len(approved_keys)
        counts["approved_already_stored"] = len(approved_keys & existing.keys())
    review, hides, conflicts = [], [], []
    apply_quarantine(source, existing, counts, review, hides, conflicts)
    inserts, updates = select_changes(
        prepared_rows, existing, counts, review, hides, conflicts, collected_at=collected_at,
        snapshot_at=snapshot_at, publish_new=publish_new, approved_keys=approved_keys,
    )
    if conflicts:
        raise ImportConflict(conflicts)
    write_changes(cursor, inserts, updates, batch_size)
    write_hides(cursor, source.source_kind, hides, batch_size)
    review.sort(key=lambda item: (item["source_record_id"], item["reason"]))
    result = {**counts, "review": review} if review else dict(counts)
    if approval:
        result["approval"] = approval
    write_history(cursor, source, "SNAPSHOT", snapshot_at, collected_at, result)
    return result


def write_history(cursor, source, mode, snapshot_at, collected_at, result):
    from psycopg2.extras import Json

    cursor.execute("""
        INSERT INTO public.restaurant_import_runs
            (source_kind, source_sha256, import_mode, source_snapshot_at, source_collected_at, input_rows,
             result_counts)
        VALUES (%s, %s, %s, %s, %s, %s, %s)
    """, (source.source_kind, source.sha256, mode, snapshot_at, collected_at, source.counts["raw_rows"],
          Json(result)))


def write_initial_inserts(cursor, inserts, batch_size):
    """INITIAL mode: plain INSERT. A concurrent or leftover row with the same key fails the whole transaction
    (unique violation) instead of being skipped or overwritten."""
    from psycopg2.extras import execute_values

    statement = f"INSERT INTO public.restaurants ({', '.join(COLUMNS)}) VALUES %s"
    for batch in batched(inserts, batch_size):
        execute_values(cursor, statement, batch, page_size=batch_size)
        if cursor.rowcount != len(batch):
            raise ImportAborted("write count changed during apply")


def apply_initial_transaction(cursor, source, prepared_rows, *, collected_at, batch_size, approved_keys,
                              approval, package=None):
    """Internal: INITIAL load of an empty source kind (caller commits). No supplier snapshot time is known, so
    restaurants.source_snapshot_at and the history snapshot stay NULL. Only approved candidates are inserted.

    package: summary of a verified refined package (stage 12), kept in result_counts["package"]; None when the
    source file itself was parsed."""
    if approved_keys is None or not approval:
        raise ImportAborted("initial load needs a verified approval manifest")
    _acquire_lock(cursor)
    _check_schema(cursor)
    package_sha256 = package["sha256"] if package else None
    if not check_initial(cursor, source.source_kind, source.sha256, approval["manifest_sha256"], package_sha256):
        # A replay is a no-op only while the stored rows still are the approved set the history describes.
        cursor.execute("SELECT source_record_id FROM public.restaurants WHERE source_kind = %s", (source.source_kind,))
        if {row[0] for row in cursor.fetchall()} != set(approved_keys):
            raise ImportAborted(f"{source.source_kind} history records this INITIAL load but the stored restaurants "
                                "differ from its approved IDs; nothing is changed, investigate before any action")
        return {"duplicate_file": 1, "import_mode": "INITIAL"}
    counts = Counter(missing_from_file=0, quarantined_keys=len(source.held_keys),
                     approved_keys=len(approved_keys), approved_already_stored=0)
    if source.superseded_quarantine:
        counts["superseded_quarantine_rows"] = sum(source.superseded_quarantine.values())
    review, hides, conflicts = [], [], []
    apply_quarantine(source, {}, counts, review, hides, conflicts)
    inserts, updates = select_changes(
        prepared_rows, {}, counts, review, hides, conflicts, collected_at=collected_at, snapshot_at=None,
        publish_new=True, approved_keys=approved_keys,
    )
    if conflicts or updates or hides or review:
        raise ImportAborted("initial load planned changes to stored restaurants")
    write_initial_inserts(cursor, inserts, batch_size)
    result = {**counts, "import_mode": "INITIAL", "supplier_snapshot": "unverified", "approval": approval}
    if package:
        result["package"] = package
    write_history(cursor, source, "INITIAL", None, collected_at, result)
    return result
