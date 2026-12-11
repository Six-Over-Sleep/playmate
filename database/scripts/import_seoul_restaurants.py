"""Seoul public restaurant licences (stage 8): review lists, approval manifest and a guarded apply path.

Run from the repository root with pyproj pinned (see docs/RESTAURANT_IMPORT_GUIDE.md):

    uv run --locked --no-sync --with pyproj==3.8.0 python -m database.scripts.import_seoul_restaurants <command>

review          DB-free: parse both CSVs, write UTF-8 BOM review lists outside the repository.
build-manifest  DB-free: turn a reviewed candidate list plus supplier snapshot evidence into an approval manifest
                (mode SNAPSHOT), or with --initial-load into an INITIAL manifest without a supplier snapshot time.
apply           Validates the source file against the manifest. Without --execute it never connects (dry-run).
                --execute writes to a local rehearsal database (default --target rehearsal).
                An INITIAL manifest is accepted only with --initial-load, and --initial-load only with one.
                --target production (stage 9) accepts only INITIAL manifests: DB-free dry-run by default,
                --preflight for read-only target/role/privilege/schema checks, --execute for the INITIAL load
                (also needs --confirm-database playmate, --approve-manifest-sha256 and --report). The target is
                fixed in restaurant_import_production; there is no option to change it and no SNAPSHOT or force.
                --package (stage 12, production only) replaces --source with a refined package and needs
                --approve-package-sha256 for --execute: no source file, CSV parser or pyproj on the server.
build-package   DB-free (stage 12, needs pyproj): refined INITIAL package of the approved candidates of one source,
                written outside the repository (restaurant_package).

Every check that does not need the database runs before connecting. Database writes reuse
restaurant_import_core (the same transaction, freshness, quarantine and closure policy as the fixture tests).
The approver recorded in a manifest is a statement by the operator, not an authenticated identity.
"""

import argparse
import csv
import hashlib
import json
import os
import re
import sys
from collections import Counter
from contextlib import suppress
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from database.scripts.import_restaurants import (
    ApplyRefused,
    ImportAborted,
    connect_local_test_db,
    local_connection_params,
    require_local_test_db_url,
)
from database.scripts.import_seoul_restaurant_fixtures import FIXTURE_ID
from database.scripts.prepare_restaurants import (
    CENTER,
    RADII,
    SOURCE_KINDS,
    SourceError,
    make_transformer,
    prepare_row,
    read_source,
    summarize,
)
from database.scripts.restaurant_import_core import (
    BATCH_SIZE,
    SHA256,
    ImportConflict,
    apply_initial_transaction,
    apply_transaction,
    validate_source,
)
from database.scripts.restaurant_import_production import (
    PRODUCTION_TARGET,
    check_production_database,
    connect_production,
    refuse_libpq_environment,
)

ROOT = Path(__file__).resolve().parents[2]
DATASETS = {
    "SEOUL_GENERAL": {
        "provider": "서울특별시", "dataset_id": "OA-16094", "dataset_name": "서울시 일반음식점 인허가 정보",
        "dataset_url": "https://data.seoul.go.kr/dataList/OA-16094/S/1/datasetView.do",
    },
    "SEOUL_REST": {
        "provider": "서울특별시", "dataset_id": "OA-16095", "dataset_name": "서울시 휴게음식점 인허가 정보",
        "dataset_url": "https://data.seoul.go.kr/dataList/OA-16095/S/1/datasetView.do",
    },
}
# Usage terms as shown on both official dataset pages ("이용허락범위: 이용허락범위 제한 없음", checked 2026-12-10).
# No 공공누리 type is shown there. Attribution (provider and dataset name) is still displayed by the service.
LICENSE = "이용허락범위 제한 없음"
LICENSE_BASIS = "공식 데이터셋 페이지 '이용허락범위' 표기 (OA-16094·OA-16095, 2026-12-10 확인)"
# 2: adds "mode" and the official usage terms. Version 1 manifests (old license text) are refused.
MANIFEST_VERSION = 2
MODES = ("SNAPSHOT", "INITIAL")
# Only evidence that comes from the supplier itself. Download, file or processing times are not accepted.
SNAPSHOT_BASIS_TYPES = ("SUPPLIER_PUBLISHED", "SUPPLIER_CONFIRMATION")
# INITIAL: the supplier snapshot time is unknown and nothing replaces it.
INITIAL_BASIS_TYPE = "NONE_INITIAL_LOAD"
INITIAL_BASIS_REFERENCE = ("공급자 스냅샷 기준 시각 미확인 (공식 페이지·다운로드 응답에 파일별 기준 시각 없음). "
                           "음식점·적재 이력이 없는 출처의 최초 적재 전용")
REHEARSAL_DATABASE = re.compile(r"restaurant_080_rehearsal_test_[0-9a-f]{8}")
REHEARSAL_TARGET = ("127.0.0.1", "55432")
# Production (stage 9): INITIAL only. SNAPSHOT updates, baseline changes and forced runs are not supported there.
PRODUCTION_INITIAL_ONLY = "the production target accepts only an INITIAL manifest with --initial-load"
TIME_FORMAT = "%Y-%m-%d %H:%M:%S"
TIME = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2} [0-9]{2}:[0-9]{2}:[0-9]{2}")
TEXT_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f]")
MAX_MANIFEST_BYTES = 2 * 1024 * 1024
MAX_REVIEW_BYTES = 16 * 1024 * 1024
MAX_APPROVED_IDS = 5000
APPROVE_VALUES = {"Y": True, "N": False, "": False}
CATEGORY_NAMES = {"KOREAN": "한식", "CHINESE": "중식", "JAPANESE": "일식", "WESTERN": "양식", "SNACK": "분식",
                  "CAFE": "카페", "GROUP_DINING": "회식", "ETC": "기타"}
# Name hints for the reviewer, never a decision. Hangul keywords match anywhere, Latin ones as whole words,
# "re:" entries as regular expressions (스테이 but not 스테이크·스테이키).
HINT_RULES = (
    ("구내식당·위탁급식 여부 확인", ("구내", "사내", "직원식당", "사원식당", "임직원", "급식", "기숙사", "연수원",
                                "케이터링", "에프에스", "푸드서비스", "(주)", "주식회사", "푸드")),
    ("외부인 출입 제한 시설 여부 확인", ("병원", "학교", "대학", "캠퍼스", "어린이집", "유치원", "교회", "성당",
                                   "청사", "구청", "주민센터", "복지관", "경로당", "도서관", "체육관", "군부대",
                                   "교도소", "공장")),
    ("주 업종이 음식점이 아닐 수 있음", ("PC방", "피씨", "PC카페", "호텔", "re:스테이(?![크키])", "홀덤",
                                   "지에스25", "GS25", "CU", "씨유", "세븐일레븐", "이마트24", "이마트 24")),
    ("대형마트·매장 내 코너 여부 확인", ("롯데마트", "홈플러스", "이마트")),
)
FORMULA_START = ("=", "+", "-", "@", "\t", "\r")

MANIFEST_KEYS = {"manifest_version", "mode", "source", "supplier_snapshot", "review", "approved_ids"}
SOURCE_KEYS = {"source_kind", "provider", "dataset_id", "dataset_name", "dataset_url", "license", "file_sha256",
               "file_bytes", "input_rows", "collected_at"}
SNAPSHOT_KEYS = {"at", "basis_type", "basis_reference"}
REVIEW_KEYS = {"approved_by", "approved_at"}

REVIEW_COLUMNS = (
    "source_kind", "source_record_id", "source_sha256", "사업장명", "카테고리", "원본 업태", "도로명주소", "지번주소",
    "교육장 직선거리(m)", "예상 도보 시간(분)", "인허가 상태", "최종수정일자", "데이터갱신일자", "카카오맵 검색 링크",
    "중복 의심 그룹", "운영자 확인 표시", "자동 판정",
)
CANDIDATE_COLUMNS = (*REVIEW_COLUMNS, "공개 승인 여부", "검수 사유")
OTHER_COLUMNS = (*REVIEW_COLUMNS, "검수 메모")


class ManifestError(ApplyRefused):
    """The approval manifest or reviewed list does not match its source or policy."""


# ---------------------------------------------------------------------------------------------------------------
# Paths and small parsers
# ---------------------------------------------------------------------------------------------------------------
def outside_repository(path: Path) -> Path:
    resolved = path.resolve()
    if resolved == ROOT or ROOT in resolved.parents:
        raise ApplyRefused("review lists, manifests and reports must stay outside the repository")
    return resolved


def parse_time(value, label):
    if not isinstance(value, str) or not TIME.fullmatch(value):
        raise ManifestError(f"{label} must be a local time 'YYYY-MM-DD HH:MM:SS'")
    try:
        return datetime.strptime(value, TIME_FORMAT)
    except ValueError:
        raise ManifestError(f"{label} is not a valid time") from None


def plain_text(value, label, *, minimum=1, maximum=200):
    if not isinstance(value, str) or not minimum <= len(value.strip()) <= maximum or TEXT_CONTROL.search(value):
        raise ManifestError(f"{label} must be {minimum}-{maximum} characters without control characters")
    return value.strip()


def _no_duplicate_keys(pairs):
    keys = [key for key, _ in pairs]
    if len(keys) != len(set(keys)):
        raise ManifestError("duplicate JSON key in manifest")
    return dict(pairs)


def _reject_constant(value):
    raise ManifestError(f"invalid JSON constant {value}")


def _exact_keys(value, keys, label):
    if not isinstance(value, dict) or set(value) != keys:
        raise ManifestError(f"{label} must have exactly the keys {sorted(keys)}")
    return value


def _count(value, label):
    if not isinstance(value, int) or isinstance(value, bool) or value < 1:
        raise ManifestError(f"{label} must be a positive integer")
    return value


# ---------------------------------------------------------------------------------------------------------------
# Approval manifest
# ---------------------------------------------------------------------------------------------------------------
@dataclass(frozen=True, slots=True)
class Approval:
    manifest_sha256: str
    mode: str
    source_kind: str
    file_sha256: str
    file_bytes: int
    input_rows: int
    collected_at: datetime
    snapshot_at: datetime | None
    snapshot_basis_type: str
    snapshot_basis_reference: str
    approved_by: str
    approved_at: datetime
    approved_ids: frozenset[str]

    def history(self):
        """Summary kept in restaurant_import_runs.result_counts["approval"] (no row content)."""
        digest = hashlib.sha256("\n".join(sorted(self.approved_ids)).encode("utf-8")).hexdigest()
        return {
            "manifest_sha256": self.manifest_sha256, "manifest_version": MANIFEST_VERSION, "mode": self.mode,
            "dataset_id": DATASETS[self.source_kind]["dataset_id"], "approved_count": len(self.approved_ids),
            "approved_ids_sha256": digest, "approved_by": self.approved_by,
            "approved_at": self.approved_at.strftime(TIME_FORMAT),
            "snapshot_basis_type": self.snapshot_basis_type, "snapshot_basis_reference": self.snapshot_basis_reference,
        }


def parse_manifest(data: bytes) -> Approval:
    """Strict structural validation. Matching against the source file happens in verify_manifest."""
    if len(data) > MAX_MANIFEST_BYTES:
        raise ManifestError("manifest is too large")
    try:
        text = data.decode("utf-8")
        document = json.loads(text, object_pairs_hook=_no_duplicate_keys, parse_constant=_reject_constant)
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise ManifestError("manifest is not valid UTF-8 JSON") from None
    _exact_keys(document, MANIFEST_KEYS, "manifest")
    if document["manifest_version"] != MANIFEST_VERSION or isinstance(document["manifest_version"], bool):
        raise ManifestError(f"unsupported manifest_version (expected {MANIFEST_VERSION})")
    mode = document["mode"]
    if mode not in MODES:
        raise ManifestError(f"mode must be one of {list(MODES)}")
    source = _exact_keys(document["source"], SOURCE_KEYS, "source")
    kind = source["source_kind"]
    if kind not in DATASETS:
        raise ManifestError("unknown source_kind")
    expected = DATASETS[kind]
    for key, value in expected.items():
        if source[key] != value:
            raise ManifestError(f"source.{key} does not match the official {kind} dataset")
    if source["license"] != LICENSE:
        raise ManifestError("source.license does not match the official usage terms")
    if not isinstance(source["file_sha256"], str) or not SHA256.fullmatch(source["file_sha256"]):
        raise ManifestError("source.file_sha256 must be 64 lowercase hex characters")
    snapshot = _exact_keys(document["supplier_snapshot"], SNAPSHOT_KEYS, "supplier_snapshot")
    if mode == "INITIAL":
        # No time may be stated: an INITIAL load must not look like a confirmed snapshot.
        if snapshot["at"] is not None or snapshot["basis_type"] != INITIAL_BASIS_TYPE:
            raise ManifestError(f"an INITIAL manifest needs supplier_snapshot.at = null and "
                                f"basis_type {INITIAL_BASIS_TYPE}")
        snapshot_at = None
    else:
        if snapshot["basis_type"] not in SNAPSHOT_BASIS_TYPES:
            raise ManifestError(f"supplier_snapshot.basis_type must be one of {list(SNAPSHOT_BASIS_TYPES)}")
        snapshot_at = parse_time(snapshot["at"], "supplier_snapshot.at")
    review = _exact_keys(document["review"], REVIEW_KEYS, "review")
    ids = document["approved_ids"]
    if not isinstance(ids, list) or len(ids) > MAX_APPROVED_IDS or any(not isinstance(i, str) for i in ids):
        raise ManifestError(f"approved_ids must be a list of at most {MAX_APPROVED_IDS} strings")
    duplicates = sorted(key for key, count in Counter(ids).items() if count > 1)
    if duplicates:
        raise ManifestError(f"duplicate approved IDs: {duplicates[:10]}")
    return Approval(
        manifest_sha256=hashlib.sha256(data).hexdigest(), mode=mode, source_kind=kind,
        file_sha256=source["file_sha256"],
        file_bytes=_count(source["file_bytes"], "source.file_bytes"),
        input_rows=_count(source["input_rows"], "source.input_rows"),
        collected_at=parse_time(source["collected_at"], "source.collected_at"),
        snapshot_at=snapshot_at,
        snapshot_basis_type=snapshot["basis_type"],
        snapshot_basis_reference=plain_text(snapshot["basis_reference"], "supplier_snapshot.basis_reference",
                                            minimum=10, maximum=500),
        approved_by=plain_text(review["approved_by"], "review.approved_by", maximum=100),
        approved_at=parse_time(review["approved_at"], "review.approved_at"),
        approved_ids=frozenset(ids),
    )


def candidate_problem(prepared):
    """Why a parsed row is not an automatic public candidate (None when it is one)."""
    row = prepared.license
    if prepared.initial_candidate:
        return None
    if row.business_status != "LICENSE_ACTIVE":
        return "not_active_license"
    if prepared.exact_distance_m is None:
        return "no_valid_coordinates"
    if prepared.exact_distance_m > RADII[-1]:
        return "outside_1km"
    if row.source_modified_at is None:
        return "missing_modified_at"
    return f"business_type_{prepared.suitability}"


def verify_manifest(approval: Approval, source, prepared_by_key, *, now=None):
    """Bind the manifest to the parsed file: kind, bytes, hash, row count, candidates and timestamps."""
    if approval.source_kind != source.source_kind:
        raise ManifestError("manifest source_kind does not match the source file")
    if (approval.file_sha256, approval.file_bytes, approval.input_rows) != (
            source.sha256, source.byte_count, source.counts["raw_rows"]):
        raise ManifestError("manifest file hash, size or row count does not match the source file")
    problems = {}
    for key in sorted(approval.approved_ids):
        if key in source.held_keys:
            problems[key] = "quarantined_key"
        elif key not in prepared_by_key:
            problems[key] = "not_in_source"
        elif reason := candidate_problem(prepared_by_key[key]):
            problems[key] = reason
    if problems:
        sample = dict(list(problems.items())[:20])
        raise ManifestError(f"{len(problems)} approved IDs are not current public candidates: {sample}")
    if not approval.collected_at <= approval.approved_at:
        raise ManifestError("expected collected_at <= approved_at")
    if approval.snapshot_at is not None and not approval.snapshot_at <= approval.collected_at:
        raise ManifestError("expected supplier snapshot <= collected_at <= approved_at")
    now = now or datetime.now()
    if approval.approved_at > now:
        raise ManifestError("review.approved_at is in the future")
    latest = max((t for row in source.rows.values() for t in (row.source_modified_at, row.source_updated_at)
                  if t is not None), default=None)
    # Consistency only: a row cannot change after the file was collected. This bound is never stored or used
    # as a supplier snapshot time.
    if latest is not None and latest > approval.collected_at:
        raise ManifestError("the file has rows changed after collected_at")
    if approval.snapshot_at is not None and latest is not None and latest > approval.snapshot_at:
        raise ManifestError("the file has rows changed after the stated supplier snapshot time")


# ---------------------------------------------------------------------------------------------------------------
# Source loading shared by build-manifest and apply
# ---------------------------------------------------------------------------------------------------------------
def load_source(path: Path, kind: str, transformer):
    source = read_source(path, kind)
    validate_source(source)
    fixture_keys = [key for key in (*source.rows, *source.held_keys) if FIXTURE_ID.fullmatch(key)]
    if fixture_keys:
        raise ApplyRefused("reserved synthetic fixture IDs are not accepted by the real-file loader")
    prepared = {key: prepare_row(source.rows[key], transformer) for key in sorted(source.rows)}
    return source, prepared


def rehearsal_url(environ):
    url = require_local_test_db_url(environ)
    target = local_connection_params(url)
    if not REHEARSAL_DATABASE.fullmatch(target["dbname"]) or (target["hostaddr"], target["port"]) != REHEARSAL_TARGET:
        raise ApplyRefused("--execute needs a local rehearsal database restaurant_080_rehearsal_test_<8 hex> "
                           "on 127.0.0.1:55432")
    return url


def check_mode(approval: Approval, initial_load: bool):
    """The INITIAL path must be asked for explicitly, and the explicit flag only accepts an INITIAL manifest."""
    if (approval.mode == "INITIAL") != bool(initial_load):
        raise ManifestError("an INITIAL manifest needs --initial-load, and --initial-load needs an INITIAL manifest "
                            f"(manifest mode: {approval.mode})")


def _require_approval_hash(approve_manifest_sha256, batch_size):
    if not isinstance(approve_manifest_sha256, str) or not SHA256.fullmatch(approve_manifest_sha256):
        raise ApplyRefused("--approve-manifest-sha256 with the reviewed manifest hash is required")
    if not 1 <= batch_size <= BATCH_SIZE:
        raise ApplyRefused("invalid batch size")


def verified_approval(manifest_path: Path, *, approve_manifest_sha256, initial_load) -> Approval:
    """DB-free: parse the manifest, compare its hash with the approved hash (when given) and the mode flag."""
    approval = parse_manifest(_read_limited(manifest_path, MAX_MANIFEST_BYTES))
    if approve_manifest_sha256 is not None and approval.manifest_sha256 != approve_manifest_sha256:
        raise ManifestError("manifest hash differs from the approved hash (the manifest changed after approval?)")
    check_mode(approval, initial_load)
    return approval


def verified_input(source_path: Path, kind: str, manifest_path: Path, *, approve_manifest_sha256, initial_load,
                   transformer, now):
    """DB-free: approved manifest hash, mode flag, source parse and manifest-to-source binding."""
    approval = verified_approval(manifest_path, approve_manifest_sha256=approve_manifest_sha256,
                                 initial_load=initial_load)
    transformer = transformer if transformer is not None else make_transformer()
    source, prepared = load_source(source_path, kind, transformer)
    verify_manifest(approval, source, prepared, now=now)
    return approval, source, prepared


def write_reviewed(cursor, approval: Approval, source, prepared, batch_size, package=None):
    """The one write step for both targets: the shared transaction core, chosen by manifest mode.

    package: history summary of a verified refined package (stage 12, INITIAL only), None for a parsed file."""
    if approval.mode == "INITIAL":
        return apply_initial_transaction(
            cursor, source, list(prepared.values()), collected_at=approval.collected_at,
            batch_size=batch_size, approved_keys=approval.approved_ids, approval=approval.history(),
            package=package,
        )
    if package is not None:
        raise ImportAborted("a refined package is only accepted for an INITIAL load")
    return apply_transaction(
        cursor, source, list(prepared.values()), collected_at=approval.collected_at,
        snapshot_at=approval.snapshot_at, publish_new=True, batch_size=batch_size,
        approved_keys=approval.approved_ids, approval=approval.history(),
    )


def apply_reviewed(source_path: Path, kind: str, manifest_path: Path, *, approve_manifest_sha256: str,
                   environ=None, transformer=None, batch_size=BATCH_SIZE, now=None, initial_load=False):
    """Write one reviewed real-format file to the local rehearsal database. All checks run before connecting."""
    _require_approval_hash(approve_manifest_sha256, batch_size)
    url = rehearsal_url(environ)
    approval, source, prepared = verified_input(
        source_path, kind, manifest_path, approve_manifest_sha256=approve_manifest_sha256,
        initial_load=initial_load, transformer=transformer, now=now)
    connection = connect_local_test_db(url)
    try:
        with connection, connection.cursor() as cursor:
            return write_reviewed(cursor, approval, source, prepared, batch_size)
    finally:
        connection.close()


# ---------------------------------------------------------------------------------------------------------------
# Production target (stage 9): INITIAL only, fixed target policy, separate loader role
# ---------------------------------------------------------------------------------------------------------------
def _production_input(source_path, kind, manifest_path, *, approve_manifest_sha256, confirm_database, initial_load,
                      environ, transformer, now, target, package_path=None, approve_package_sha256=None):
    """Everything that does not need the production database, in the same order as the rehearsal path:
    flags and environment first, then the manifest, then the source file or (stage 12) the refined package.
    Returns (approval, source, prepared, package info or None). The package path never reads a source file."""
    if (source_path is None) == (package_path is None):
        raise ApplyRefused("give exactly one of --source (parse the source file) or --package (refined package)")
    if not initial_load:
        raise ManifestError(PRODUCTION_INITIAL_ONLY)
    if confirm_database != target.dbname:
        raise ApplyRefused(f"--confirm-database must name the production database ({target.dbname})")
    refuse_libpq_environment(os.environ if environ is None else environ, os.environ)
    if package_path is not None:
        from database.scripts.restaurant_package import verified_package

        return verified_package(package_path, kind, manifest_path, approve_manifest_sha256=approve_manifest_sha256,
                                approve_package_sha256=approve_package_sha256, initial_load=initial_load, now=now)
    approval, source, prepared = verified_input(
        source_path, kind, manifest_path, approve_manifest_sha256=approve_manifest_sha256,
        initial_load=initial_load, transformer=transformer, now=now)
    if approval.mode != "INITIAL":
        raise ManifestError(PRODUCTION_INITIAL_ONLY)
    return approval, source, prepared, None


def _package_fields(package):
    """Package part of a production result (None for the source-file path)."""
    if package is None:
        return {}
    from database.scripts.restaurant_package import deployed_code_matches

    return {"package": {"sha256": package["sha256"], "bytes": package["bytes"], "records": package["records"],
                        "format_version": package["format_version"], "generator": package["generator"],
                        "generator_code_matches_deployed": deployed_code_matches(package)}}


def _package_history(package):
    if package is None:
        return None
    from database.scripts.restaurant_package import history_entry

    return history_entry(package)


def readiness_of(state, approval: Approval, source, package_sha256=None):
    """Compare the read-only source state with this manifest and load path (also the recovery check after
    commit_unknown). package_sha256: the refined package of this run, None when the source file is parsed."""
    if not state["runs"] and not state["restaurants"]:
        return "ready_for_initial_load"
    approved_digest = approval.history()["approved_ids_sha256"]
    recorded = state["recorded"]
    if (len(recorded) == 1 and recorded[0]["import_mode"] == "INITIAL"
            and recorded[0]["source_sha256"] == source.sha256
            and recorded[0]["manifest_sha256"] == approval.manifest_sha256
            and recorded[0]["approved_ids_sha256"] == approved_digest
            and recorded[0]["package_sha256"] == package_sha256
            and state["stored_ids_sha256"] == approved_digest
            and state["restaurants"] == len(approval.approved_ids)):
        return "initial_already_recorded_matches_this_manifest (a rerun is a duplicate_file no-op)"
    return ("blocked (the source already has restaurants or history that do not match this manifest, "
            "load path or package)")


def _precheck(connection, kind):
    """Read-only checks on the open connection. A driver error here happens before any write: refused."""
    import psycopg2

    try:
        return check_production_database(connection, kind)
    except psycopg2.Error as error:
        raise ApplyRefused(f"database error during the read-only production checks: {db_error_text(error)}") from None


def _close_quietly(connection):
    with suppress(Exception):   # closing must not replace the recorded outcome
        connection.close()


def preflight_production(source_path: Path | None, kind: str, manifest_path: Path, *, confirm_database, environ=None,
                         transformer=None, now=None, initial_load=False, target=PRODUCTION_TARGET,
                         connect=None, package_path=None, approve_package_sha256=None):
    """Read-only: verify the files, connect, check target, role, privileges, 071 and the source state. No write."""
    approval, source, _, package = _production_input(
        source_path, kind, manifest_path, approve_manifest_sha256=None, confirm_database=confirm_database,
        initial_load=initial_load, environ=environ, transformer=transformer, now=now, target=target,
        package_path=package_path, approve_package_sha256=approve_package_sha256)
    connection, summary = (connect or connect_production)(environ, target)
    try:
        checks = _precheck(connection, kind)
    finally:
        _close_quietly(connection)
    package_sha256 = package["sha256"] if package else None
    return {"target": summary, "checks": checks,
            "readiness": readiness_of(checks["source_state"], approval, source, package_sha256),
            "manifest_sha256": approval.manifest_sha256, "source_sha256": source.sha256,
            "approved_count": len(approval.approved_ids),
            "approved_ids_sha256": approval.history()["approved_ids_sha256"], **_package_fields(package)}


# Outcomes of a production write. Only the COMMIT request can leave the result unknown: before it PostgreSQL
# cannot have committed anything (autocommit is off); a COMMIT the server answered with an error was rolled back.
class WriteAborted(ImportAborted):
    """A database error before COMMIT was sent, or a COMMIT the server rejected. Nothing was committed."""

    def __init__(self, phase, error, rollback_confirmed):
        self.phase, self.db_error, self.rollback_confirmed = phase, db_error(error), rollback_confirmed
        super().__init__(f"database error during {phase}; nothing was committed ({db_error_text(error)})")


class CommitUnknown(Exception):
    """COMMIT was sent but its result could not be read (connection lost). The data may or may not be committed."""

    def __init__(self, error):
        self.db_error = db_error(error)
        super().__init__(f"COMMIT result unknown ({db_error_text(error)}); check with --preflight before any retry")


def db_error(error):
    """Driver error summary without connection details: class, SQLSTATE and the server's primary message only."""
    diag = getattr(error, "diag", None)
    return {"class": type(error).__name__, "sqlstate": getattr(error, "pgcode", None),
            "message": getattr(diag, "message_primary", None) if diag is not None else None}


def db_error_text(error):
    summary = db_error(error)
    return ", ".join(f"{key}={value}" for key, value in summary.items() if value)


def _server_rejected(error):
    import psycopg2

    return isinstance(error, psycopg2.Error) and getattr(error, "pgcode", None) is not None


def apply_production(source_path: Path | None, kind: str, manifest_path: Path, *, approve_manifest_sha256: str,
                     confirm_database, environ=None, transformer=None, batch_size=BATCH_SIZE, now=None,
                     initial_load=False, target=PRODUCTION_TARGET, connect=None, package_path=None,
                     approve_package_sha256=None):
    """INITIAL load of one source into the production database. The write is the same core transaction as the
    rehearsal path; before it, the connected target, loader role, privileges and final 071 are checked.

    With package_path (stage 12) the refined package replaces the source file; it also needs the approved
    package hash. Raises ApplyRefused (nothing written), ImportAborted/WriteAborted (not committed) or
    CommitUnknown."""
    _require_approval_hash(approve_manifest_sha256, batch_size)
    if package_path is not None and (not isinstance(approve_package_sha256, str)
                                     or not SHA256.fullmatch(approve_package_sha256)):
        raise ApplyRefused("--approve-package-sha256 with the approved package hash is required for --package")
    approval, source, prepared, package = _production_input(
        source_path, kind, manifest_path, approve_manifest_sha256=approve_manifest_sha256,
        confirm_database=confirm_database, initial_load=initial_load, environ=environ, transformer=transformer,
        now=now, target=target, package_path=package_path, approve_package_sha256=approve_package_sha256)
    connection, summary = (connect or connect_production)(environ, target)
    try:
        checks = _precheck(connection, kind)
        phase = "write"
        try:
            with connection.cursor() as cursor:
                result = write_reviewed(cursor, approval, source, prepared, batch_size,
                                        package=_package_history(package))
            phase = "commit"
            connection.commit()
        except BaseException as error:
            if phase == "commit" and not _server_rejected(error):
                raise CommitUnknown(error) from None
            try:
                connection.rollback()
                rolled_back = True
            except Exception:  # noqa: BLE001 - an uncommitted transaction ends with the session anyway
                rolled_back = False
            if isinstance(error, ImportAborted):
                raise
            raise WriteAborted(phase, error, rolled_back) from None
    finally:
        _close_quietly(connection)
    return {"target": summary, "checks": checks, "result": result, **_package_fields(package)}


# ---------------------------------------------------------------------------------------------------------------
# Production report file: reserved before connecting, finished once with the real outcome
# ---------------------------------------------------------------------------------------------------------------
RESERVED_REPORT = {
    "status": "in_progress", "db_outcome": "unknown",
    "note": ("reserved before connecting; not a result. If this content remains, the run was interrupted: "
             "check the source with --preflight before doing anything else"),
}


class ReportFile:
    """--report for production runs. Created exclusively (never overwrites) before any DB access, so a bad path is
    refused while nothing was written. The placeholder says in_progress; finish() replaces it once with the
    outcome. The file is never deleted automatically: an in_progress file means an interrupted run."""

    _open = staticmethod(os.open)
    _write = staticmethod(os.write)
    _fsync = staticmethod(os.fsync)

    def __init__(self, path: Path):
        path = outside_repository(path)
        if not path.parent.is_dir():
            raise ApplyRefused("the --report directory does not exist or is not a directory")
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
        try:
            self.fd = self._open(path, flags, 0o600)
        except FileExistsError:
            raise ApplyRefused("the --report file already exists; reports are never overwritten") from None
        except OSError as error:
            raise ApplyRefused(f"the --report file cannot be created ({type(error).__name__})") from None
        self.path = path
        try:
            self._replace(_report_text(RESERVED_REPORT))
        except OSError as error:
            self._close()
            raise ApplyRefused(f"the --report file cannot be written ({type(error).__name__}); "
                               "an empty or partial file may remain") from None

    def _replace(self, text):
        data = text.encode("utf-8")
        os.lseek(self.fd, 0, os.SEEK_SET)
        os.ftruncate(self.fd, 0)
        view = memoryview(data)
        while view:
            view = view[self._write(self.fd, view):]
        self._fsync(self.fd)

    def _close(self):
        fd, self.fd = self.fd, None
        if fd is not None:
            os.close(fd)

    def finish(self, text):
        """Write the outcome and close. Returns None or the OSError class name (the caller reports it)."""
        try:
            self._replace(text)
            self._close()
            return None
        except OSError as error:
            with suppress(OSError):
                self._close()
            return type(error).__name__


def _read_limited(path: Path, limit: int) -> bytes:
    with path.open("rb") as stream:
        data = stream.read(limit + 1)
    if len(data) > limit:
        raise ManifestError(f"{path.name} is too large")
    return data


# ---------------------------------------------------------------------------------------------------------------
# Review lists (DB-free)
# ---------------------------------------------------------------------------------------------------------------
def spreadsheet_safe(value):
    """Keep CSV cells from being evaluated as spreadsheet formulas."""
    text = "" if value is None else str(value)
    return "'" + text if text.startswith(FORMULA_START) else text


def building_key(row):
    road = " ".join((row.road_address or "").split())
    if road:
        return "R:" + re.split(r"\s*[,(]", road, maxsplit=1)[0]
    lot = (row.lot_address or "").split()
    return "L:" + " ".join(lot[:4]) if lot else None


def name_key(name):
    return re.sub(r"[\W_]+", "", name.casefold())


def duplicate_groups(entries):
    """Label rows that may describe the same restaurant. Never merges anything.

    D-xxx: same building (road address up to the building number) and equal or contained names.
    N-xxx: equal names at different buildings within the radius (chains or relocations).
    """
    labels = {id(entry): [] for entry in entries}

    def group(prefix, members_list):
        for number, members in enumerate(members_list, start=1):
            label = f"{prefix}-{number:03d} ({len(members)}건)"
            for entry in members:
                labels[id(entry)].append(label)

    by_building = {}
    for entry in entries:
        key = building_key(entry["prepared"].license)
        if key:
            by_building.setdefault(key, []).append(entry)
    building_groups = []
    for key in sorted(by_building):
        members = by_building[key]
        parent = list(range(len(members)))

        def find(i):
            while parent[i] != i:
                parent[i] = parent[parent[i]]
                i = parent[i]
            return i
        for i, a in enumerate(members):
            for j in range(i + 1, len(members)):
                x, y = name_key(a["prepared"].license.name), name_key(members[j]["prepared"].license.name)
                if x and y and (x == y or (min(len(x), len(y)) >= 2 and (x in y or y in x))):
                    parent[find(j)] = find(i)
        clusters = {}
        for i, entry in enumerate(members):
            clusters.setdefault(find(i), []).append(entry)
        building_groups += [c for c in clusters.values() if len(c) > 1]
    group("D", building_groups)
    by_name = {}
    for entry in entries:
        by_name.setdefault(name_key(entry["prepared"].license.name), []).append(entry)
    name_groups = [members for key, members in sorted(by_name.items())
                   if key and len({building_key(m["prepared"].license) for m in members}) > 1]
    group("N", name_groups)
    return labels, len(building_groups), len(name_groups)


def _has_keyword(name, keyword):
    if keyword.startswith("re:"):
        return re.search(keyword[3:], name) is not None
    if keyword.isascii() and keyword.isalnum():
        return re.search(rf"(?<![a-z]){re.escape(keyword.casefold())}(?![a-z])", name.casefold()) is not None
    return keyword.casefold() in name.casefold()


def restricted_hint(row):
    hints = []
    for label, keywords in HINT_RULES:
        found = [re.sub(r"^re:|\(\?.*\)$", "", word) for word in keywords if _has_keyword(row.name, word)]
        if found:
            hints.append(f"{label} (상호: {', '.join(found)})")
    return "; ".join(hints)


def review_entry(prepared, sha256):
    row = prepared.license
    if prepared.initial_candidate:
        decision, list_name = "자동 공개 후보: 1km 이내·정상 인허가·허용 업태 (실제 영업 여부는 미확인)", "candidate"
    elif prepared.suitability == "excluded":
        decision, list_name = f"제외: 업태 '{row.business_type}' (주점·편의점·키즈카페 정책)", "excluded"
    elif row.source_modified_at is None:
        decision, list_name = "검수 대기: 최종수정일자 없음", "pending"
    else:
        decision, list_name = f"검수 대기: 업태 '{row.business_type or '(빈 값)'}' 미분류", "pending"
    return {"prepared": prepared, "sha256": sha256, "decision": decision, "list": list_name}


def review_cells(entry, duplicate_label):
    from backend.app.schemas.restaurant import map_search_url

    prepared = entry["prepared"]
    row = prepared.license
    code = prepared.category_code
    return [
        row.source_kind, row.source_record_id, entry["sha256"], row.name, f"{code} {CATEGORY_NAMES[code]}",
        row.business_type, row.road_address, row.lot_address, prepared.distance_m, prepared.walk_minutes,
        f"정상 인허가 {row.source_status_code}/{row.source_detail_status_code} (영업 확인 아님)",
        row.source_modified_at, row.source_updated_at,
        map_search_url(row.name, row.road_address, row.lot_address),
        duplicate_label, restricted_hint(row), entry["decision"],
    ]


def write_csv(path: Path, header, rows):
    with path.open("x", encoding="utf-8-sig", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(header)
        for row in rows:
            writer.writerow([spreadsheet_safe(cell) for cell in row])


def distance_band(distance_m):
    for limit in RADII:
        if distance_m <= limit:
            return f"~{limit}m"
    return "outside"


def build_review(sources, out_dir: Path, transformer):
    """sources: [(kind, path)]. Writes candidate, pending and excluded lists and a summary JSON."""
    out_dir = outside_repository(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    entries, summaries, identities = [], {}, {}
    for kind, path in sources:
        source = read_source(path, kind)
        summaries[kind] = summarize(source, transformer, identities)
        for key in sorted(source.rows):
            prepared = prepare_row(source.rows[key], transformer)
            row = prepared.license
            if (row.business_status == "LICENSE_ACTIVE" and prepared.exact_distance_m is not None
                    and prepared.exact_distance_m <= RADII[-1]):
                entries.append(review_entry(prepared, source.sha256))
        del source
    labels, building_groups, name_groups = duplicate_groups(entries)
    lists = {"candidate": [], "pending": [], "excluded": []}
    for entry in sorted(entries, key=lambda e: (e["prepared"].distance_m, e["prepared"].license.source_kind,
                                                 e["prepared"].license.source_record_id)):
        cells = review_cells(entry, "; ".join(labels[id(entry)]))
        lists[entry["list"]].append(cells + (["N", ""] if entry["list"] == "candidate" else [""]))
    files = {"candidate": "restaurant_candidates.csv", "pending": "restaurant_review_pending.csv",
             "excluded": "restaurant_excluded.csv"}
    for name, rows in lists.items():
        write_csv(out_dir / files[name], CANDIDATE_COLUMNS if name == "candidate" else OTHER_COLUMNS, rows)
    candidates = [e for e in entries if e["list"] == "candidate"]
    summary = {
        "generated_note": "DB 무접속 검수 자료. 생성 시각은 공급자 스냅샷 시각이 아니다.",
        "datasets": {kind: {**DATASETS[kind], "license": LICENSE, "license_basis": LICENSE_BASIS}
                     for kind, _ in sources},
        "center": {"latitude": CENTER[0], "longitude": CENTER[1]},
        "sources": {kind: {"sha256": s["sha256"], "bytes": s["bytes"], "counts": s["counts"],
                           "held_keys": s["held_keys"], "decisions": s["decisions"]}
                    for kind, s in summaries.items()},
        "lists": {name: {"file": files[name], "rows": len(rows)} for name, rows in lists.items()},
        "candidates_by_kind": Counter(e["prepared"].license.source_kind for e in candidates),
        "candidates_by_category": Counter(e["prepared"].category_code for e in candidates),
        "candidates_by_distance": Counter(distance_band(e["prepared"].exact_distance_m) for e in candidates),
        "candidates_by_category_distance": Counter(
            f"{e['prepared'].category_code} {distance_band(e['prepared'].exact_distance_m)}" for e in candidates),
        "pending_reasons": Counter(e["decision"] for e in entries if e["list"] == "pending"),
        "excluded_reasons": Counter(e["decision"] for e in entries if e["list"] == "excluded"),
        "duplicate_groups": {"same_building_similar_name": building_groups, "same_name_other_building": name_groups,
                             "rows_marked": sum(1 for e in entries if labels[id(e)])},
        "duplicate_marked_by_list": Counter(e["list"] for e in entries if labels[id(e)]),
        "operator_hints": Counter(f"{e['list']}: {hint.split(' (')[0]}" for e in entries
                                  for hint in restricted_hint(e["prepared"].license).split("; ") if hint),
    }
    with (out_dir / "review_summary.json").open("x", encoding="utf-8") as stream:
        json.dump(summary, stream, ensure_ascii=False, indent=2, sort_keys=True, default=str)
    return summary


# ---------------------------------------------------------------------------------------------------------------
# Manifest builder (DB-free)
# ---------------------------------------------------------------------------------------------------------------
def approved_ids_from_review(path: Path, kind: str, sha256: str):
    """Read a reviewed candidate list saved as UTF-8 CSV. Only 'Y' approves; blank and 'N' do not."""
    try:
        text = _read_limited(path, MAX_REVIEW_BYTES).decode("utf-8-sig")
    except UnicodeDecodeError:
        raise ManifestError("reviewed list must be saved as UTF-8 CSV") from None
    reader = csv.DictReader(text.splitlines())
    required = {"source_kind", "source_record_id", "source_sha256", "공개 승인 여부"}
    if not reader.fieldnames or not required <= set(reader.fieldnames):
        raise ManifestError(f"reviewed list needs the columns {sorted(required)}")
    approved, problems = [], []
    for line, record in enumerate(reader, start=2):
        if record["source_kind"] != kind:
            continue
        decision = (record["공개 승인 여부"] or "").strip().upper()
        if decision not in APPROVE_VALUES:
            problems.append(f"line {line}: 공개 승인 여부 must be Y, N or blank")
        if record["source_sha256"] != sha256:
            problems.append(f"line {line}: source_sha256 differs from the source file")
        if APPROVE_VALUES.get(decision):
            approved.append(record["source_record_id"])
    if problems:
        raise ManifestError("; ".join(problems[:20]))
    duplicates = sorted(key for key, count in Counter(approved).items() if count > 1)
    if duplicates:
        raise ManifestError(f"duplicate approved IDs in reviewed list: {duplicates[:10]}")
    return sorted(approved)


def build_manifest(*, kind, source_path, reviewed_path, out_path, collected_at, snapshot_at, basis_type,
                   basis_reference, approved_by, approved_at, transformer=None, now=None, initial_load=False):
    """initial_load=True writes an INITIAL manifest: no snapshot time, basis NONE_INITIAL_LOAD."""
    if initial_load:
        if (snapshot_at, basis_type, basis_reference) != (None, None, None):
            raise ManifestError("--initial-load does not take supplier snapshot arguments")
        basis_type, basis_reference = INITIAL_BASIS_TYPE, INITIAL_BASIS_REFERENCE
    elif None in (snapshot_at, basis_type, basis_reference):
        raise ManifestError("--snapshot-at, --snapshot-basis-type and --snapshot-basis-reference are required "
                            "(or --initial-load for an empty source)")
    out_path = outside_repository(out_path)
    transformer = transformer if transformer is not None else make_transformer()
    source, prepared = load_source(source_path, kind, transformer)
    document = {
        "manifest_version": MANIFEST_VERSION,
        "mode": "INITIAL" if initial_load else "SNAPSHOT",
        "source": {**DATASETS[kind], "source_kind": kind, "license": LICENSE, "file_sha256": source.sha256,
                   "file_bytes": source.byte_count, "input_rows": source.counts["raw_rows"],
                   "collected_at": collected_at},
        "supplier_snapshot": {"at": snapshot_at, "basis_type": basis_type, "basis_reference": basis_reference},
        "review": {"approved_by": approved_by, "approved_at": approved_at},
        "approved_ids": approved_ids_from_review(reviewed_path, kind, source.sha256),
    }
    data = (json.dumps(document, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")
    approval = parse_manifest(data)
    verify_manifest(approval, source, prepared, now=now)
    with out_path.open("xb") as stream:
        stream.write(data)
    return approval


# ---------------------------------------------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------------------------------------------
def _report_text(result):
    return json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True, default=str) + "\n"


def _print_quietly(text, stream=None):
    """Printing is not part of the outcome: a closed stdout must not turn a committed load into an error."""
    try:
        print(text, file=stream or sys.stdout, flush=True)
        return True
    except (OSError, ValueError):
        return False


# Production exit codes. 0-2 keep their meaning; 3 and 4 are new and never mean "nothing was written".
EXIT_OK, EXIT_ABORTED, EXIT_REFUSED, EXIT_COMMITTED_REPORT_FAILED, EXIT_COMMIT_UNKNOWN = 0, 1, 2, 3, 4


def _finish_production(result, code, report):
    """Print the outcome, then write it to the reserved report. A report failure never changes what the database
    did: after a commit it becomes committed_report_failed (exit 3) with the full outcome on stdout/stderr."""
    text = _report_text(result)
    _print_quietly(text.rstrip("\n"))
    failure = report.finish(text) if report is not None else None
    if failure is None:
        return code
    committed = result.get("db_committed") is True
    notice = {"status": "committed_report_failed" if committed else "report_failed",
              "db_outcome": result["status"], "db_committed": result.get("db_committed"),
              "report_error": failure, "report": str(report.path), "outcome": result}
    _print_quietly(_report_text(notice).rstrip("\n"), sys.stderr)
    if committed:
        return EXIT_COMMITTED_REPORT_FAILED
    return code if code != EXIT_OK else EXIT_REFUSED


def _emit(result, report: Path | None):
    text = json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True, default=str)
    print(text)
    if report is not None:
        with outside_repository(report).open("x", encoding="utf-8") as stream:
            stream.write(text + "\n")


def _main_production(args, environ):
    """Production CLI. Every outcome is classified by what the database did (see RESTAURANT_IMPORT_GUIDE.md):
    refused (2, nothing written), aborted (1, not committed), applied/duplicate_file (0), committed_report_failed
    (3, committed but the report failed) and commit_unknown (4). Nothing is deleted or retried automatically."""
    if args.execute and args.preflight:
        raise ApplyRefused("--execute and --preflight cannot be combined")
    if args.execute and args.report is None:
        raise ApplyRefused("--report <path outside the repository> is required for a production load")
    report = ReportFile(args.report) if args.report is not None else None     # refused here: nothing reserved
    base = {"target": "production", "source_kind": args.source_kind}
    try:
        result, code = _run_production(args, environ, base)
    except CommitUnknown as error:
        result, code = ({**base, "status": "commit_unknown", "db_committed": None, "error": str(error),
                         "db_error": error.db_error}, EXIT_COMMIT_UNKNOWN)
    except ImportConflict as error:
        result, code = ({**base, "status": "aborted", "db_committed": False, "error": str(error),
                         "conflicts": error.conflicts}, EXIT_ABORTED)
    except WriteAborted as error:
        result, code = ({**base, "status": "aborted", "db_committed": False, "error": str(error),
                         "phase": error.phase, "db_error": error.db_error,
                         "rollback_confirmed": error.rollback_confirmed}, EXIT_ABORTED)
    except ImportAborted as error:
        result, code = ({**base, "status": "aborted", "db_committed": False, "error": str(error)}, EXIT_ABORTED)
    except (ApplyRefused, SourceError, OSError) as error:
        if report is None:
            raise
        result, code = {**base, "status": "refused", "db_write": False, "error": str(error)}, EXIT_REFUSED
        _print_quietly(f"refused: {error}", sys.stderr)
    return _finish_production(result, code, report)


def _run_production(args, environ, base):
    options = {"confirm_database": args.confirm_database, "environ": environ, "initial_load": args.initial_load,
               "package_path": args.package, "approve_package_sha256": args.approve_package_sha256}
    if args.execute:
        outcome = apply_production(args.source, args.source_kind, args.manifest,
                                   approve_manifest_sha256=args.approve_manifest_sha256, **options)
        status = "duplicate_file" if "duplicate_file" in outcome["result"] else "applied"
        return {**base, "status": status, "db_committed": True, **outcome}, EXIT_OK
    if args.preflight:
        outcome = preflight_production(args.source, args.source_kind, args.manifest, **options)
        ready = outcome["readiness"] == "ready_for_initial_load"
        return ({**base, "status": "preflight_ok" if ready else "preflight_not_ready", "db_write": False, **outcome},
                EXIT_OK if ready else EXIT_ABORTED)
    if not args.initial_load:
        raise ManifestError(PRODUCTION_INITIAL_ONLY)
    approve = "--approve-manifest-sha256 <manifest_sha256>"
    if args.package is not None:
        from database.scripts.restaurant_package import verified_package

        # DB-free package check on the server: never reads a source file, no CSV parser, no pyproj.
        approval, source, prepared, package = verified_package(
            args.package, args.source_kind, args.manifest, approve_manifest_sha256=args.approve_manifest_sha256,
            approve_package_sha256=args.approve_package_sha256, initial_load=True)
        approve += " --package <package> --approve-package-sha256 <package.sha256>"
    else:
        approval, source, prepared = verified_input(args.source, args.source_kind, args.manifest,
                                                    approve_manifest_sha256=None, initial_load=True,
                                                    transformer=None, now=None)
        package = None
    if approval.mode != "INITIAL":
        raise ManifestError(PRODUCTION_INITIAL_ONLY)
    return ({**base, "status": "verified", "db_connection": False, "mode": approval.mode,
             "supplier_snapshot": "unverified", "manifest_sha256": approval.manifest_sha256,
             "source_sha256": source.sha256, "approved_count": len(approval.approved_ids),
             "approved_ids_sha256": approval.history()["approved_ids_sha256"],
             "candidates": sum(p.initial_candidate for p in prepared.values()), **_package_fields(package),
             "next": ("--preflight --confirm-database playmate, then after user approval --execute --initial-load "
                      f"--confirm-database playmate {approve} --report <new path>")},
            EXIT_OK)


def main(argv=None, environ=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    review = commands.add_parser("review", help="DB-free review lists")
    review.add_argument("--general", type=Path, required=True)
    review.add_argument("--rest", type=Path, required=True)
    review.add_argument("--out", type=Path, required=True)
    builder = commands.add_parser("build-manifest", help="DB-free approval manifest")
    builder.add_argument("--source-kind", choices=SOURCE_KINDS, required=True)
    builder.add_argument("--source", type=Path, required=True)
    builder.add_argument("--reviewed", type=Path, required=True)
    builder.add_argument("--out", type=Path, required=True)
    builder.add_argument("--collected-at", required=True)
    builder.add_argument("--initial-load", action="store_true",
                         help="INITIAL manifest for an empty source: no supplier snapshot time")
    builder.add_argument("--snapshot-at")
    builder.add_argument("--snapshot-basis-type", choices=SNAPSHOT_BASIS_TYPES)
    builder.add_argument("--snapshot-basis-reference")
    builder.add_argument("--approved-by", required=True)
    builder.add_argument("--approved-at", required=True)
    packager = commands.add_parser("build-package",
                                   help="DB-free: refined INITIAL package of the approved candidates (stage 12)")
    packager.add_argument("--source-kind", choices=SOURCE_KINDS, required=True)
    packager.add_argument("--source", type=Path, required=True)
    packager.add_argument("--manifest", type=Path, required=True)
    packager.add_argument("--approve-manifest-sha256", required=True)
    packager.add_argument("--out", type=Path, required=True)
    apply = commands.add_parser("apply", help="verify a manifest; --execute writes to the rehearsal target or, INITIAL only, production")
    apply.add_argument("--source-kind", choices=SOURCE_KINDS, required=True)
    apply.add_argument("--source", type=Path, help="the approved source file (exactly one of --source/--package)")
    apply.add_argument("--package", type=Path,
                       help="production only (stage 12): refined package from build-package instead of --source")
    apply.add_argument("--approve-package-sha256", help="with --package: the approved package hash")
    apply.add_argument("--manifest", type=Path, required=True)
    apply.add_argument("--execute", action="store_true")
    apply.add_argument("--initial-load", action="store_true",
                       help="required for (and only accepted with) an INITIAL manifest")
    apply.add_argument("--target", choices=("rehearsal", "production"), default="rehearsal")
    apply.add_argument("--preflight", action="store_true",
                       help="production only: read-only target, role, privilege and schema checks (no write)")
    apply.add_argument("--confirm-database", help="production only: must name the fixed production database")
    apply.add_argument("--approve-manifest-sha256")
    apply.add_argument("--report", type=Path)
    args = parser.parse_args(argv)
    try:
        if args.command == "review":
            summary = build_review([("SEOUL_GENERAL", args.general), ("SEOUL_REST", args.rest)], args.out,
                                   make_transformer())
            _emit({"status": "review_written", "out": str(args.out.resolve()), **summary["lists"],
                   "candidates_by_kind": summary["candidates_by_kind"]}, None)
            return 0
        if args.command == "build-manifest":
            approval = build_manifest(
                kind=args.source_kind, source_path=args.source, reviewed_path=args.reviewed, out_path=args.out,
                collected_at=args.collected_at, snapshot_at=args.snapshot_at, basis_type=args.snapshot_basis_type,
                basis_reference=args.snapshot_basis_reference, approved_by=args.approved_by,
                approved_at=args.approved_at, initial_load=args.initial_load)
            _emit({"status": "manifest_written", "mode": approval.mode, "manifest_sha256": approval.manifest_sha256,
                   "approved_count": len(approval.approved_ids)}, None)
            return 0
        if args.command == "build-package":
            from database.scripts.restaurant_package import (
                build_package,
                generator_info,
            )

            _emit(build_package(args.source_kind, args.source, args.manifest, args.out,
                                approve_manifest_sha256=args.approve_manifest_sha256, generator=generator_info()),
                  None)
            return 0
        if (args.source is None) == (args.package is None):
            raise ApplyRefused("give exactly one of --source (source file) or --package (refined package)")
        if args.package is not None and args.target != "production":
            raise ApplyRefused("--package is only for --target production (stage 12 refined package)")
        if args.approve_package_sha256 is not None and args.package is None:
            raise ApplyRefused("--approve-package-sha256 needs --package")
        if args.report is not None:
            outside_repository(args.report)
        if args.target == "production":
            return _main_production(args, environ)
        if args.preflight or args.confirm_database is not None:
            raise ApplyRefused("--preflight and --confirm-database are only for --target production")
        if args.execute:
            result = apply_reviewed(args.source, args.source_kind, args.manifest,
                                    approve_manifest_sha256=args.approve_manifest_sha256, environ=environ,
                                    initial_load=args.initial_load)
            _emit({"status": "applied" if "duplicate_file" not in result else "duplicate_file",
                   "target": "rehearsal", "result": result}, args.report)
            return 0
        approval = parse_manifest(_read_limited(args.manifest, MAX_MANIFEST_BYTES))
        check_mode(approval, args.initial_load)
        source, prepared = load_source(args.source, args.source_kind, make_transformer())
        verify_manifest(approval, source, prepared)
        initial = approval.mode == "INITIAL"
        _emit({"status": "verified", "db_connection": False, "mode": approval.mode,
               "supplier_snapshot": "unverified" if initial else approval.snapshot_at,
               "manifest_sha256": approval.manifest_sha256,
               "source_sha256": source.sha256, "approved_count": len(approval.approved_ids),
               "candidates": sum(p.initial_candidate for p in prepared.values()),
               "next": ("rerun with --execute " + ("--initial-load " if initial else "")
                        + "--approve-manifest-sha256 <manifest_sha256> after user approval")},
              args.report)
        return 0
    except ImportConflict as error:
        _emit({"status": "aborted", "error": str(error), "conflicts": error.conflicts}, args.report)
        return 1
    except ImportAborted as error:
        _emit({"status": "aborted", "error": str(error), "conflicts": []}, args.report)
        return 1
    except (ApplyRefused, SourceError, OSError) as error:
        print(f"refused: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
