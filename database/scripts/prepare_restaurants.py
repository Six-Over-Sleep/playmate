"""Read Seoul licensing CSVs and report a DB-free preparation run."""

import argparse
import csv
import hashlib
import io
import json
import math
import re
import time
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from pathlib import Path

SOURCE_KINDS = ("SEOUL_GENERAL", "SEOUL_REST")
FIELDS = (
    "관리번호", "사업장명", "도로명주소", "지번주소", "업태구분명", "영업상태코드",
    "상세영업상태코드", "폐업일자", "최종수정일자", "데이터갱신일자", "좌표정보(X)", "좌표정보(Y)",
)
ID_FIELD = FIELDS[0]
CENTER = (37.4682826508417, 126.886200814697)
RADII = (250, 500, 750, 1000)
EARTH_RADIUS_M = 6371008.8
MAX_FILE_BYTES = 512 * 1024 * 1024
MAX_RECORD_CHARS = 128 * 1024
MAX_ROWS = 1_000_000
PROJ_VERSION = "3.8.0"

PUBLIC_CATEGORIES = {
    "한식": "KOREAN", "중식": "CHINESE", "중국식": "CHINESE", "일식": "JAPANESE",
    "경양식": "WESTERN", "분식": "SNACK", "김밥": "SNACK", "도시락": "SNACK",
    "김밥(도시락)": "SNACK", "커피숍": "CAFE", "카페": "CAFE", "까페": "CAFE",
    "전통찻집": "CAFE",
}
EXCLUDED_BARS = frozenset({
    "감성주점", "정종/대포집/소주방", "호프", "소주방", "주점", "요리 주점",
    "일반 유흥 주점", "무도 유흥 주점", "단란주점", "유흥주점", "생맥주 전문",
})
EXCLUDED_TYPES = EXCLUDED_BARS | {"편의점", "키즈카페"}
REFERENCE_BAR = re.compile(r"주점|유흥|단란|무도|생맥주|정종/대포집/소주방")
CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f]")
DAMAGED = re.compile(r"[\udc80-\udcff]")
DAY = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
TIMESTAMP = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2} [0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?")


class SourceError(ValueError):
    """Invalid file structure or unsafe input size."""


class RowError(ValueError):
    """A reason code safe to include in aggregate reports."""


class HashingReader(io.RawIOBase):
    def __init__(self, source):
        self.source = source
        self.digest = hashlib.sha256()
        self.size = 0

    def readable(self):
        return True

    def readinto(self, buffer):
        count = self.source.readinto(buffer)
        self.size += count
        if self.size > MAX_FILE_BYTES:
            raise SourceError("file_too_large")
        self.digest.update(memoryview(buffer)[:count])
        return count


class BoundedLines:
    """Limit the whole logical CSV record, including quoted newlines."""

    def __init__(self, stream):
        self.stream = stream
        self.remaining = MAX_RECORD_CHARS

    def __iter__(self):
        return self

    def __next__(self):
        line = self.stream.readline(self.remaining + 1)
        if not line:
            raise StopIteration
        self.remaining -= len(line)
        if self.remaining < 0:
            raise SourceError("csv_record_too_large")
        return line

    def record(self, reader):
        self.remaining = MAX_RECORD_CHARS
        try:
            return next(reader, None)
        except csv.Error as error:
            raise SourceError(f"invalid_csv_at_line_{reader.line_num}") from error


@dataclass(frozen=True, slots=True)
class LicenseRow:
    source_kind: str
    source_record_id: str
    name: str
    road_address: str | None
    lot_address: str | None
    business_type: str
    source_status_code: str | None
    source_detail_status_code: str | None
    closed_date: date | None
    source_modified_at: datetime | None
    source_updated_at: datetime | None
    xy: tuple[float, float] | None
    coordinate_issue: str | None
    incomplete_xy: tuple[str, str] | None

    @property
    def business_status(self):
        codes = self.source_status_code, self.source_detail_status_code
        if codes == ("01", "01") and self.closed_date is None:
            return "LICENSE_ACTIVE"
        if codes == ("03", "02"):
            return "CLOSED"
        return "UNVERIFIED"

    def content(self):
        return (
            self.name, self.road_address, self.lot_address, self.business_type, self.source_status_code,
            self.source_detail_status_code, self.closed_date, self.xy, self.incomplete_xy,
        )


@dataclass(frozen=True, slots=True)
class PreparedRow:
    license: LicenseRow
    latitude: float | None
    longitude: float | None
    exact_distance_m: float | None
    distance_m: int | None
    walk_minutes: int | None
    coordinate_issue: str | None
    category_code: str
    suitability: str
    initial_candidate: bool

    def fields_for_storage(self, *, collected_at: datetime, snapshot_at: datetime | None = None):
        """Project staging fields. 7-3 must choose safe INSERT and UPDATE columns separately."""
        row = self.license
        status = row.business_status
        return {
            "source_kind": row.source_kind, "source_record_id": row.source_record_id,
            "name": row.name, "road_address": row.road_address, "lot_address": row.lot_address,
            "source_status_code": row.source_status_code, "source_detail_status_code": row.source_detail_status_code,
            "closed_date": row.closed_date, "source_modified_at": row.source_modified_at,
            "source_updated_at": row.source_updated_at, "source_snapshot_at": snapshot_at,
            "source_collected_at": collected_at, "business_status": status,
            "verification_result": "LICENSE_DIRECT" if status != "UNVERIFIED" else None,
            "latitude": self.latitude, "longitude": self.longitude, "distance_m": self.distance_m,
            "walk_minutes": self.walk_minutes, "category_code": self.category_code, "visibility": "HIDDEN",
        }


@dataclass(frozen=True, slots=True)
class HeldRecord:
    """Evidence kept for one quarantined record of an identified key.

    Fields are read independently: a damaged or unparsable field is never replaced by another value.
    modified_state is "valid", "missing" or "unreadable"; modified_at is set only when "valid".
    closure_evidence is True only when both status codes are readable and equal 03/02.
    """

    reason: str
    modified_at: datetime | None
    modified_state: str
    closure_evidence: bool


@dataclass(slots=True)
class SourceRows:
    source_kind: str
    sha256: str
    byte_count: int
    counts: Counter
    errors: Counter
    encoding_fields: Counter
    rows: dict[str, LicenseRow]
    held_keys: dict[str, str]
    observed_types: Counter = field(default_factory=Counter)
    # Quarantined keys -> evidence of every record of that key, sorted for input-order independence.
    held_records: dict[str, tuple[HeldRecord, ...]] = field(default_factory=dict)
    # Keys applied from a valid row that is strictly newer than every quarantined record of the same key.
    superseded_quarantine: dict[str, int] = field(default_factory=dict)


def valid_id(value):
    return 1 <= len(value) <= 64 and bool(value.strip()) and not CONTROL.search(value) and not DAMAGED.search(value)


def parse_date(value, pattern, convert, reason):
    if not value:
        return None
    if pattern.fullmatch(value):
        try:
            return convert(value)
        except ValueError:
            pass
    raise RowError(reason)


def parse_xy(x, y):
    if not x or not y:
        return None, "missing"
    try:
        xy = float(x), float(y)
    except ValueError:
        return None, "invalid"
    if not all(math.isfinite(v) for v in xy) or xy == (0, 0):
        return None, "invalid"
    return xy, None


def parse_row(values, source_kind):
    record_id = values[0]
    if not valid_id(record_id):
        raise RowError("invalid_identifier")
    name, road, lot, business_type, status, detail, closed, modified, updated, x, y = (
        value.strip() for value in values[1:]
    )
    for value, limit, label in (
        (name, 100, "name"), (road, 200, "road_address"), (lot, 200, "lot_address"),
        (status, 16, "status"), (detail, 16, "detail_status"), (business_type, 100, "business_type"),
    ):
        if len(value) > limit or CONTROL.search(value):
            raise RowError(f"invalid_{label}")
    if not name:
        raise RowError("missing_name")
    xy, issue = parse_xy(x, y)
    return LicenseRow(
        source_kind, record_id, name, road or None, lot or None, business_type, status or None, detail or None,
        parse_date(closed, DAY, date.fromisoformat, "invalid_closed_date"),
        parse_date(modified, TIMESTAMP, datetime.fromisoformat, "invalid_modified_at"),
        parse_date(updated, TIMESTAMP, datetime.fromisoformat, "invalid_updated_at"),
        xy, issue, (x, y) if issue else None,
    )


def held_evidence(values, damaged_indexes, reason):
    """Read version and closure evidence from a rejected row without trusting damaged fields.

    values follow FIELDS order. damaged_indexes are positions in values that contain decoding damage.
    """
    def readable(position):
        value = values[position]
        if position in damaged_indexes or DAMAGED.search(value) or CONTROL.search(value):
            return None
        return value.strip()

    modified = readable(8)
    if modified is None:
        modified_at, state = None, "unreadable"
    elif not modified:
        modified_at, state = None, "missing"
    else:
        try:
            modified_at, state = parse_date(modified, TIMESTAMP, datetime.fromisoformat, "invalid"), "valid"
        except RowError:
            modified_at, state = None, "unreadable"
    codes = readable(5), readable(6)
    return HeldRecord(reason, modified_at, state, codes == ("03", "02"))


def parsed_evidence(row, reason):
    """Evidence of a fully parsed row whose key is quarantined (duplicate conflicts, mixed files)."""
    state = "valid" if row.source_modified_at is not None else "missing"
    return HeldRecord(reason, row.source_modified_at, state, row.business_status == "CLOSED")


def _evidence_order(record):
    return (record.reason, record.modified_state, record.modified_at or datetime.min, record.closure_evidence)


def resolve_duplicates(candidates):
    """Return a winner, or hold the key when any version cannot be resolved."""
    if any(row.source_modified_at is None for row in candidates):
        return None, "missing_duplicate_version", 0
    versions = {}
    for row in candidates:
        version = row.source_modified_at
        previous = versions.get(version)
        if previous and previous.content() != row.content():
            return None, "same_version_conflict", 0
        if previous is None or (row.source_updated_at or datetime.min) > (previous.source_updated_at or datetime.min):
            versions[version] = row
    return versions[max(versions)], None, len(candidates) - len(versions)


def read_source(path: Path, source_kind: str) -> SourceRows:
    if source_kind not in SOURCE_KINDS:
        raise SourceError("invalid_source_kind")
    if not path.is_file() or path.stat().st_size > MAX_FILE_BYTES:
        raise SourceError("invalid_file_or_size")
    parsed_by_key, invalid_by_key = {}, {}
    counts, errors, encoding_fields, observed_types = Counter(), Counter(), Counter(), Counter()
    with path.open("rb") as file:
        raw = HashingReader(file)
        with io.TextIOWrapper(io.BufferedReader(raw), encoding="cp949", errors="surrogateescape", newline="") as stream:
            lines = BoundedLines(stream)
            reader = csv.reader(lines, strict=True)
            header = lines.record(reader)
            if not header:
                raise SourceError("empty_file")
            header = [name.strip() for name in header]
            if any(not name or DAMAGED.search(name) or CONTROL.search(name) for name in header):
                raise SourceError("invalid_header")
            if len(set(header)) != len(header):
                raise SourceError("duplicate_header")
            if missing := set(FIELDS) - set(header):
                raise SourceError("missing_headers: " + ", ".join(sorted(missing)))
            indexes = [header.index(name) for name in FIELDS]
            selected = set(indexes)
            while (row := lines.record(reader)) is not None:
                counts["raw_rows"] += 1
                if counts["raw_rows"] > MAX_ROWS:
                    raise SourceError("too_many_rows")
                damaged_fields = [(i, len(matches)) for i, value in enumerate(row)
                                  if (matches := DAMAGED.findall(value))]
                if damaged_fields:
                    counts["damaged_rows"] += 1
                    counts["damaged_bytes"] += sum(n for _, n in damaged_fields)
                    for i, n in damaged_fields:
                        encoding_fields[FIELDS[indexes.index(i)] if i in selected and len(row) == len(header)
                                        else "unused_or_unknown"] += n
                if len(row) != len(header):
                    errors["row_width"] += 1
                    counts["unidentified_rows"] += 1
                    if damaged_fields:
                        counts["damaged_quarantined_rows"] += 1
                    continue
                values = [row[i] for i in indexes]
                identifier = values[0]
                if not any(i == indexes[4] for i, _ in damaged_fields):
                    business_type = values[4].strip()
                    if len(business_type) <= 100 and not CONTROL.search(business_type):
                        observed_types[business_type] += 1
                try:
                    if any(i in selected for i, _ in damaged_fields):
                        raise RowError("damaged_identifier" if DAMAGED.search(identifier) else "damaged_managed_field")
                    parsed = parse_row(values, source_kind)
                except RowError as error:
                    errors[str(error)] += 1
                    if damaged_fields:
                        counts["damaged_quarantined_rows"] += 1
                    if valid_id(identifier):
                        damaged_positions = {indexes.index(i) for i, _ in damaged_fields if i in selected}
                        invalid_by_key.setdefault(identifier, []).append(
                            held_evidence(values, damaged_positions, str(error)))
                    else:
                        counts["unidentified_rows"] += 1
                    continue
                counts["parsed_rows"] += 1
                if damaged_fields:
                    counts["damaged_unused_fields_only_accepted"] += 1
                parsed_by_key.setdefault(identifier, []).append(parsed)
    if not counts["raw_rows"]:
        raise SourceError("empty_file_body")
    rows, held, held_records, superseded = {}, {}, {}, {}
    counts["duplicate_extra_rows_identified"] = 0      # 이전 출력 형식 유지 (중복이 없어도 0으로 기록)
    for identifier in sorted(parsed_by_key.keys() | invalid_by_key.keys()):
        valid, invalid = parsed_by_key.get(identifier, []), invalid_by_key.get(identifier, [])
        if len(valid) > 1:
            counts["duplicate_extra_rows_parsed"] += len(valid) - 1
        if len(valid) + len(invalid) > 1:
            counts["duplicate_extra_rows_identified"] += len(valid) + len(invalid) - 1
        winner, reason, identical = valid[0] if len(valid) == 1 else None, None, 0
        if len(valid) > 1:
            winner, reason, identical = resolve_duplicates(valid)
        if invalid:
            # A valid row wins only when its version is strictly newer than every quarantined record.
            # Otherwise the newer or incomparable quarantined record may describe a later state.
            newest_valid = winner.source_modified_at if winner is not None else None
            if newest_valid is not None and all(
                    record.modified_at is not None and record.modified_at < newest_valid for record in invalid):
                superseded[identifier] = len(invalid)
                counts["superseded_quarantine_rows"] += len(invalid)
            else:
                winner, reason = None, "invalid_row_for_key"
        if winner is None:
            held[identifier] = reason
            held_records[identifier] = tuple(sorted(
                [*invalid, *(parsed_evidence(row, reason) for row in valid)], key=_evidence_order))
            if valid:
                counts["parsed_rows_held"] += len(valid)
            continue
        rows[identifier] = winner
        if len(valid) > 1:
            counts["identical_duplicate_rows_removed"] += identical
            counts["older_version_rows_removed"] += len(valid) - identical - 1
    counts["parse_failed_rows"] = sum(errors.values())
    counts["resolved_rows"] = len(rows)
    return SourceRows(source_kind, raw.digest.hexdigest(), raw.size, counts, errors, encoding_fields,
                      rows, held, observed_types, held_records, superseded)


def make_transformer():
    try:
        import pyproj
    except ImportError as error:
        raise SourceError(f"run with uv --with pyproj=={PROJ_VERSION} (see import guide)") from error
    return pyproj.Transformer.from_crs(5174, 4326, always_xy=True)


def haversine(latitude, longitude):
    lat1, lon1 = map(math.radians, CENTER)
    lat2, lon2 = map(math.radians, (latitude, longitude))
    a = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 2 * EARTH_RADIUS_M * math.asin(min(1, math.sqrt(a)))


def distance_fields(exact_m):
    displayed = math.floor(exact_m + 0.5)
    return displayed, max(1, (displayed + 66) // 67), exact_m <= RADII[-1]


def classify_type(business_type):
    if business_type in PUBLIC_CATEGORIES:
        return PUBLIC_CATEGORIES[business_type], "allowlist"
    if business_type in EXCLUDED_TYPES:
        return "ETC", "excluded"
    return "ETC", "review"


def prepare_row(row, transformer):
    if row.xy is None:
        return prepare_wgs84(row, None)
    x_lon, y_lat = transformer.transform(*row.xy)
    return prepare_wgs84(row, (y_lat, x_lon))


def prepare_wgs84(row, coordinates):
    """Distance, category and candidate decision from WGS84 (latitude, longitude) or None.

    Shared by prepare_row (local EPSG:5174 conversion) and the refined package loader (stage 12), which receives
    coordinates already converted locally and must not need pyproj."""
    lat = lon = exact = displayed = walk = None
    issue = row.coordinate_issue
    in_radius = False
    if coordinates is not None:
        y_lat, x_lon = coordinates
        if math.isfinite(x_lon) and math.isfinite(y_lat) and 37.4 <= y_lat <= 37.72 and 126.75 <= x_lon <= 127.2:
            lat, lon = y_lat, x_lon
            exact = haversine(lat, lon)
            displayed, walk, in_radius = distance_fields(exact)
        else:
            issue = "outside_expected_range"
    category, suitability = classify_type(row.business_type)
    initial = (in_radius and row.business_status == "LICENSE_ACTIVE"
               and row.source_modified_at is not None and suitability == "allowlist")
    return PreparedRow(row, lat, lon, exact, displayed, walk, issue, category, suitability, initial)


def summarize(source, transformer, identity_groups):
    statuses, coords, categories, decisions = Counter(), Counter(), Counter(), Counter()
    nearby_types, nearby_categories, public_categories, radius, reference = (
        Counter(), Counter(), Counter(), Counter(), Counter()
    )
    for row in source.rows.values():
        prepared = prepare_row(row, transformer)
        status = row.business_status
        statuses[status] += 1
        coords[prepared.coordinate_issue or "valid"] += 1
        categories[prepared.category_code] += 1
        distance = prepared.exact_distance_m
        if distance is not None and status == "LICENSE_ACTIVE":
            for limit in RADII:
                if distance <= limit:
                    radius[limit] += 1
        if distance is None or distance > RADII[-1] or status != "LICENSE_ACTIVE":
            if status == "CLOSED" and prepared.coordinate_issue == "missing":
                decisions["closed_missing_coordinates"] += 1
            continue
        reference["active"] += 1
        if not REFERENCE_BAR.search(row.business_type):
            reference["active_no_bar"] += 1
            if row.business_type not in {"편의점", "키즈카페"}:
                reference["active_no_bar_convenience_kids"] += 1
        nearby_types[row.business_type] += 1
        nearby_categories[prepared.category_code] += 1
        if prepared.initial_candidate:
            decisions["initial_candidate"] += 1
            public_categories[prepared.category_code] += 1
        elif prepared.suitability == "excluded":
            decisions[f"exclude:{row.business_type}"] += 1
        elif row.source_modified_at is None:
            decisions["review:missing_modified_at"] += 1
        else:
            decisions[f"review:{row.business_type or '(blank)'}"] += 1
        address = row.road_address or row.lot_address
        if address:
            identity = tuple(" ".join(value.split()).casefold() for value in (row.name, address))
            identity_groups.setdefault(identity, set()).add((row.source_kind, row.source_record_id))
    business_types = {
        key or "(blank)": {"observed": count, "active_within_1km": nearby_types[key],
                           "category": classify_type(key)[0], "policy": classify_type(key)[1]}
        for key, count in sorted(source.observed_types.items())
    }
    counts = source.counts
    if (counts["raw_rows"] != counts["parsed_rows"] + counts["parse_failed_rows"]
            or counts["parsed_rows"] != counts["resolved_rows"] + counts["parsed_rows_held"]
            + counts["identical_duplicate_rows_removed"] + counts["older_version_rows_removed"]
            or sum(statuses.values()) != counts["resolved_rows"]
            or sum(coords.values()) != counts["resolved_rows"]):
        raise RuntimeError("inconsistent_counts")
    return {
        "sha256": source.sha256, "bytes": source.byte_count, "counts": counts, "row_errors": source.errors,
        "encoding_fields": source.encoding_fields, "held_keys": Counter(source.held_keys.values()),
        "held_evidence": Counter(
            f"{record.modified_state}:{'closure' if record.closure_evidence else 'no_closure'}"
            for records in source.held_records.values() for record in records
        ),
        "superseded_quarantine_keys": len(source.superseded_quarantine),
        "business_status": statuses, "coordinates": coords, "categories_all": categories,
        "active_by_radius_m": {limit: radius[limit] for limit in RADII},
        "active_categories_within_1km": nearby_categories, "candidate_categories": public_categories,
        "decisions": decisions, "business_types": business_types, "reference_filters_within_1km": reference,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--general", type=Path)
    parser.add_argument("--rest", type=Path)
    args = parser.parse_args(argv)
    sources = [(kind, path) for kind, path in zip(SOURCE_KINDS, (args.general, args.rest)) if path is not None]
    if not sources:
        parser.error("provide --general and/or --rest")
    started = time.perf_counter()
    processing_started_at = datetime.now(timezone.utc)
    results, identities = {}, {}
    try:
        if len(sources) == 2 and all(path.is_file() for _, path in sources):
            if sources[0][1].samefile(sources[1][1]):
                raise SourceError("use_distinct_source_files")
        transformer = make_transformer()
        for kind, path in sources:
            source = read_source(path, kind)
            results[kind] = summarize(source, transformer, identities)
            del source
    except (SourceError, OSError) as error:
        parser.exit(2, f"dry-run failed: {error}\n")
    groups = [keys for keys in identities.values() if len(keys) > 1]
    print(json.dumps({
        "sources": results,
        "same_name_address_review_within_1km": {"groups": len(groups), "keys": sum(map(len, groups))},
        "center": {"latitude": CENTER[0], "longitude": CENTER[1], "address": "서울특별시 금천구 가산디지털1로 25",
                   "building_id": "1154510100106700000015494", "snapshot": "20260930"},
        "processing_started_at": processing_started_at.isoformat(),
        "elapsed_seconds": round(time.perf_counter() - started, 3),
    }, ensure_ascii=True, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
