"""Stage 12: refined INITIAL package, built locally from an approved source file and loaded on a small server.

build-package (local, DB-free, needs pyproj) parses the approved source file with the existing loader, checks it
against the approved INITIAL manifest (file hash, size, rows, candidates, times) and writes one JSON package per
source with only the approved candidates: the parsed license fields, the original X/Y text and the WGS84
coordinates converted locally. The package hash is computed outside the package and approved separately.

On the server (apply --target production --package) the source file is not needed and no CSV parser or pyproj
runs. Each record is rebuilt with the same row parser (prepare_restaurants.parse_row) and the same distance,
category and candidate decision (prepare_wgs84), the manifest is matched with verify_manifest, and the existing
INITIAL transaction writes it (restaurant_import_core). result_counts["package"] keeps the package hash.

Trust boundary: the server re-checks everything that can be derived from the package itself (types, lengths,
licence status, closure fields, coordinate range, 1 km radius, category, approved ID set, manifest binding).
It cannot check that the records are what the source file contains or that the coordinates were converted
correctly: that rests on the local build (which re-parses the source with the approved hash) and on the
operator approving the package hash. A matching package hash proves the bytes were not changed after approval,
not that the package agrees with the source file.
"""

import hashlib
import json
import os
import re
import subprocess
from collections import Counter
from datetime import date, datetime
from pathlib import Path

from database.scripts import import_seoul_restaurants as seoul
from database.scripts.import_restaurants import ApplyRefused
from database.scripts.prepare_restaurants import (
    RowError,
    SourceError,
    SourceRows,
    parse_row,
    prepare_wgs84,
)
from database.scripts.restaurant_import_core import SHA256, validate_source

PACKAGE_FORMAT_VERSION = 1
PACKAGE_TYPE = "playmate.seoul_restaurant_initial_package"
TOOL = "database.scripts.import_seoul_restaurants build-package"
# Limits: at most MAX_APPROVED_IDS records (the manifest limit). A record is at most about 2 KiB of JSON even with
# the longest allowed name and addresses (100 + 200 + 200 characters, up to 3 UTF-8 bytes each), so 5000 records
# stay under 12 MiB. 16 MiB bounds the bytes read and parsed on the server; the real packages are far smaller.
MAX_PACKAGE_BYTES = 16 * 1024 * 1024
MAX_PACKAGE_RECORDS = seoul.MAX_APPROVED_IDS
CODE_FILES = ("prepare_restaurants.py", "restaurant_import_core.py", "import_seoul_restaurants.py",
              "restaurant_package.py")
PACKAGE_KEYS = {"package_format_version", "package_type", "source_kind", "mode", "source", "approval", "generator",
                "records"}
PACKAGE_SOURCE_KEYS = {"provider", "dataset_id", "dataset_name", "dataset_url", "license", "file_sha256",
                       "file_bytes", "input_rows", "collected_at"}
APPROVAL_KEYS = {"manifest_sha256", "approved_count", "approved_ids_sha256"}
GENERATOR_KEYS = {"tool", "git_commit", "git_dirty", "code_sha256", "pyproj", "proj"}
RECORD_KEYS = ("source_record_id", "name", "road_address", "lot_address", "business_type", "source_status_code",
               "source_detail_status_code", "closed_date", "source_modified_at", "source_updated_at", "x", "y",
               "latitude", "longitude")
REQUIRED_TEXT = {"source_record_id", "name", "business_type", "x", "y"}
VERSION_TEXT = re.compile(r"[0-9A-Za-z.+_-]{1,32}")
GIT_COMMIT = re.compile(r"[0-9a-f]{40}")


class PackageError(seoul.ManifestError):
    """The refined package does not match its format, the approved manifest or the approved package hash."""


# ---------------------------------------------------------------------------------------------------------------
# Records
# ---------------------------------------------------------------------------------------------------------------
def _text(value):
    if value is None:
        return None
    if isinstance(value, datetime | date):
        return str(value)
    return value


def encode_record(prepared):
    """Canonical package record of one prepared candidate (the inverse of decode_record)."""
    row = prepared.license
    if row.xy is None or prepared.latitude is None or prepared.longitude is None:
        raise PackageError(f"{row.source_record_id} has no converted coordinates")
    return {
        "source_record_id": row.source_record_id, "name": row.name, "road_address": row.road_address,
        "lot_address": row.lot_address, "business_type": row.business_type,
        "source_status_code": row.source_status_code, "source_detail_status_code": row.source_detail_status_code,
        "closed_date": _text(row.closed_date), "source_modified_at": _text(row.source_modified_at),
        "source_updated_at": _text(row.source_updated_at), "x": repr(row.xy[0]), "y": repr(row.xy[1]),
        "latitude": prepared.latitude, "longitude": prepared.longitude,
    }


def decode_record(record, kind, position):
    """Rebuild a PreparedRow with the source row parser and the shared decision (no pyproj)."""
    if not isinstance(record, dict) or set(record) != set(RECORD_KEYS):
        raise PackageError(f"records[{position}] must have exactly the keys {sorted(RECORD_KEYS)}")
    for key in RECORD_KEYS[:-2]:
        value = record[key]
        if not (isinstance(value, str) or (value is None and key not in REQUIRED_TEXT)):
            raise PackageError(f"records[{position}].{key} must be {'text' if key in REQUIRED_TEXT else 'text or null'}")
    for key in ("latitude", "longitude"):
        if type(record[key]) is not float:
            raise PackageError(f"records[{position}].{key} must be a decimal number")
    values = [record[key] or "" for key in RECORD_KEYS[:-2]]
    try:
        row = parse_row(values, kind)
    except RowError as error:
        raise PackageError(f"records[{position}] is invalid ({error})") from None
    prepared = prepare_wgs84(row, (record["latitude"], record["longitude"]))
    if row.xy is None or prepared.latitude is None or encode_record(prepared) != record:
        # Also rejects text that only parses after trimming or reformatting: the package must be canonical.
        raise PackageError(f"records[{position}] is not a canonical record (coordinates, text or time format)")
    return prepared


# ---------------------------------------------------------------------------------------------------------------
# Generator information (local) and code hashes
# ---------------------------------------------------------------------------------------------------------------
def code_hashes(directory: Path | None = None):
    """SHA-256 of the loader modules, line endings normalised (a Windows checkout and a Linux deploy match)."""
    directory = directory or Path(__file__).resolve().parent
    return {name: hashlib.sha256((directory / name).read_bytes().replace(b"\r\n", b"\n")).hexdigest()
            for name in CODE_FILES}


def generator_info():
    """Traceable build information: commit, whether the loader modules differ from it, code hashes, pyproj/PROJ."""
    try:
        import pyproj
    except ImportError:
        raise SourceError("build-package needs pyproj (run with uv --with pyproj==3.8.0)") from None

    root = seoul.ROOT
    paths = [str(Path("database/scripts") / name) for name in CODE_FILES]
    try:
        commit = subprocess.run(["git", "-C", str(root), "rev-parse", "HEAD"], capture_output=True, text=True,
                                check=True, timeout=30).stdout.strip()
        dirty = subprocess.run(["git", "-C", str(root), "status", "--porcelain", "--", *paths], capture_output=True,
                               text=True, check=True, timeout=30).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        raise ApplyRefused("git is needed to record the code version of a package") from None
    return {"tool": TOOL, "git_commit": commit, "git_dirty": bool(dirty), "code_sha256": code_hashes(),
            "pyproj": pyproj.__version__, "proj": pyproj.proj_version_str}


def check_generator(generator):
    seoul._exact_keys(generator, GENERATOR_KEYS, "package generator")
    hashes = generator["code_sha256"]
    if (generator["tool"] != TOOL or not isinstance(generator["git_commit"], str)
            or not GIT_COMMIT.fullmatch(generator["git_commit"]) or not isinstance(generator["git_dirty"], bool)
            or not isinstance(hashes, dict) or set(hashes) != set(CODE_FILES)
            or not all(isinstance(value, str) and SHA256.fullmatch(value) for value in hashes.values())
            or not all(isinstance(generator[key], str) and VERSION_TEXT.fullmatch(generator[key])
                       for key in ("pyproj", "proj"))):
        raise PackageError("package generator information is invalid")
    return generator


# ---------------------------------------------------------------------------------------------------------------
# Package document
# ---------------------------------------------------------------------------------------------------------------
def _expected_source(approval):
    return {**seoul.DATASETS[approval.source_kind], "license": seoul.LICENSE, "file_sha256": approval.file_sha256,
            "file_bytes": approval.file_bytes, "input_rows": approval.input_rows,
            "collected_at": approval.collected_at.strftime(seoul.TIME_FORMAT)}


def _expected_approval(approval):
    history = approval.history()
    return {"manifest_sha256": approval.manifest_sha256, "approved_count": history["approved_count"],
            "approved_ids_sha256": history["approved_ids_sha256"]}


def package_bytes(document):
    """Deterministic serialisation: sorted keys, no NaN, records sorted by ID, LF line endings."""
    text = json.dumps(document, ensure_ascii=False, sort_keys=True, indent=1, allow_nan=False)
    return (text + "\n").encode("utf-8")


def _no_duplicate_keys(pairs):
    keys = [key for key, _ in pairs]
    if len(keys) != len(set(keys)):
        raise PackageError("duplicate JSON key in package")
    return dict(pairs)


def _reject_constant(value):
    raise PackageError(f"invalid JSON constant {value} in package")


def verify_package_bytes(data: bytes, approval, kind, *, approve_package_sha256=None, now=None):
    """DB-free checks of one package against an already verified manifest. Returns (source, prepared, info)."""
    digest = hashlib.sha256(data).hexdigest()
    if approve_package_sha256 is not None and digest != approve_package_sha256:
        raise PackageError("package hash differs from the approved package hash (changed after approval?)")
    if len(data) > MAX_PACKAGE_BYTES:
        raise PackageError("package is too large")
    try:
        document = json.loads(data.decode("utf-8"), object_pairs_hook=_no_duplicate_keys,
                              parse_constant=_reject_constant)
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise PackageError("package is not valid UTF-8 JSON") from None
    seoul._exact_keys(document, PACKAGE_KEYS, "package")
    version = document["package_format_version"]
    if type(version) is not int or version != PACKAGE_FORMAT_VERSION:
        raise PackageError(f"unsupported package_format_version (expected {PACKAGE_FORMAT_VERSION})")
    if document["package_type"] != PACKAGE_TYPE:
        raise PackageError("not a refined restaurant package")
    if document["mode"] != "INITIAL" or approval.mode != "INITIAL":
        raise PackageError("a refined package is accepted only for an INITIAL manifest")
    if document["source_kind"] != kind or approval.source_kind != kind:
        raise PackageError("package source_kind does not match --source-kind and the manifest")
    if seoul._exact_keys(document["source"], PACKAGE_SOURCE_KEYS, "package source") != _expected_source(approval):
        raise PackageError("package source (dataset, licence, file hash, size, rows or collection time) does not "
                           "match the manifest")
    if seoul._exact_keys(document["approval"], APPROVAL_KEYS, "package approval") != _expected_approval(approval):
        raise PackageError("package was not built from this approval manifest (manifest hash, count or ID set)")
    generator = check_generator(document["generator"])
    records = document["records"]
    if not isinstance(records, list) or not 1 <= len(records) <= MAX_PACKAGE_RECORDS:
        raise PackageError(f"records must be a list of 1-{MAX_PACKAGE_RECORDS} records")
    prepared = {}
    previous = None
    for position, record in enumerate(records):
        row = decode_record(record, kind, position)
        key = row.license.source_record_id
        if previous is not None and key <= previous:
            raise PackageError("records must be sorted by source_record_id without duplicates "
                               f"(records[{position}])")
        previous = key
        prepared[key] = row
    missing, extra = approval.approved_ids - prepared.keys(), prepared.keys() - approval.approved_ids
    if missing or extra:
        raise PackageError(f"package IDs differ from the approved IDs: {len(missing)} missing, {len(extra)} not "
                           f"approved (e.g. {sorted(missing | extra)[:5]})")
    # The manifest-to-source binding of the file loader, with the package standing in for the parsed file:
    # approved IDs must be current public candidates (licence status, closure fields, 1 km, category, version).
    source = SourceRows(kind, approval.file_sha256, approval.file_bytes, Counter(raw_rows=approval.input_rows),
                        Counter(), Counter(), {key: row.license for key, row in prepared.items()}, {})
    validate_source(source)
    seoul.verify_manifest(approval, source, prepared, now=now)
    info = {"sha256": digest, "format_version": version, "bytes": len(data), "records": len(prepared),
            "generator": generator}
    return source, prepared, info


def read_package(path: Path) -> bytes:
    with path.open("rb") as stream:
        data = stream.read(MAX_PACKAGE_BYTES + 1)
    if len(data) > MAX_PACKAGE_BYTES:
        raise PackageError("package is too large")
    return data


def verified_package(package_path: Path, kind: str, manifest_path: Path, *, approve_manifest_sha256,
                     approve_package_sha256, initial_load, now=None):
    """Server side, DB-free: manifest (approved hash, mode) then package. Never reads the source file."""
    approval = seoul.verified_approval(manifest_path, approve_manifest_sha256=approve_manifest_sha256,
                                       initial_load=initial_load)
    if approval.mode != "INITIAL":
        raise seoul.ManifestError(seoul.PRODUCTION_INITIAL_ONLY)
    source, prepared, info = verify_package_bytes(read_package(package_path), approval, kind,
                                                  approve_package_sha256=approve_package_sha256, now=now)
    return approval, source, prepared, info


def history_entry(info):
    """What result_counts["package"] keeps: the package hash, format and generator (no records)."""
    return {"sha256": info["sha256"], "format_version": info["format_version"], "generator": info["generator"]}


def deployed_code_matches(info):
    """True when the deployed loader modules have the same normalised hashes as the code that built the package."""
    return code_hashes() == info["generator"]["code_sha256"]


# ---------------------------------------------------------------------------------------------------------------
# Local build
# ---------------------------------------------------------------------------------------------------------------
def build_package(kind: str, source_path: Path, manifest_path: Path, out_path: Path, *, approve_manifest_sha256,
                  generator, transformer=None, now=None):
    """Write the refined package of one approved INITIAL source. Returns its summary (hash computed outside)."""
    if not isinstance(approve_manifest_sha256, str) or not SHA256.fullmatch(approve_manifest_sha256):
        raise ApplyRefused("--approve-manifest-sha256 with the reviewed manifest hash is required")
    out_path = seoul.outside_repository(out_path)
    if not out_path.parent.is_dir():
        raise ApplyRefused("the --out directory does not exist or is not a directory")
    approval, source, prepared = seoul.verified_input(
        source_path, kind, manifest_path, approve_manifest_sha256=approve_manifest_sha256, initial_load=True,
        transformer=transformer, now=now)
    if approval.mode != "INITIAL":
        raise seoul.ManifestError("a refined package is built only from an INITIAL manifest")
    document = {
        "package_format_version": PACKAGE_FORMAT_VERSION, "package_type": PACKAGE_TYPE, "source_kind": kind,
        "mode": "INITIAL", "source": _expected_source(approval), "approval": _expected_approval(approval),
        "generator": check_generator(generator),
        "records": [encode_record(prepared[key]) for key in sorted(approval.approved_ids)],
    }
    data = package_bytes(document)
    # The written bytes must pass the same checks as on the server.
    _, rebuilt, info = verify_package_bytes(data, approval, kind, now=now)
    if any(rebuilt[key] != prepared[key] for key in rebuilt):
        raise PackageError("package does not reproduce the locally prepared rows")
    try:
        with out_path.open("xb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
    except FileExistsError:
        raise ApplyRefused("the --out file already exists; packages are never overwritten") from None
    return {"status": "package_written", "out": str(out_path), "package_sha256": info["sha256"],
            "package_bytes": info["bytes"], "records": info["records"], "source_kind": kind,
            "manifest_sha256": approval.manifest_sha256, "source_sha256": source.sha256,
            "approved_count": len(approval.approved_ids),
            "approved_ids_sha256": approval.history()["approved_ids_sha256"], "generator": info["generator"]}
