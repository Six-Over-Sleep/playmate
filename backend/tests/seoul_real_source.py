"""실제 서울시 인허가 형식의 합성 원본·승인 자료 (8단계 테스트 공용).

관리번호는 실제 형식(구청코드-업종-연도-번호)을 흉내 내지만 2099년 대역을 써서 실제 원본과 겹치지 않는다.
좌표는 X를 기준점에서 동쪽으로 떨어진 미터로 해석하는 가짜 변환기로 만든다 (pyproj 없이 거리 판정 고정).
"""

import csv
import hashlib
import json
import math
from datetime import datetime, timedelta
from pathlib import Path

from database.scripts import import_seoul_restaurants as real
from database.scripts import prepare_restaurants as prep

GENERAL, REST = prep.SOURCE_KINDS
T1 = datetime(2026, 10, 1, 10)            # 행 최종수정일자
SNAPSHOT = datetime(2026, 10, 30, 6)       # 합성 공급자 스냅샷 시각 (테스트 전용)
COLLECTED = datetime(2026, 10, 31, 9)
APPROVED = datetime(2026, 11, 1, 18)
KOREAN, CAFE, CONVENIENCE, OTHER = "한식", "커피숍", "편의점", "기타"
TIME = "%Y-%m-%d %H:%M:%S"


def real_id(n, kind=GENERAL):
    return f"3170000-{'101' if kind == GENERAL else '104'}-2099-{n:05d}"


def source_row(n, *, kind=GENERAL, name=None, modified=T1, updated=None, status=("01", "01"), closed="",
               east_m=10, business_type=KOREAN, road=None, lot=None, xy=None):
    road = road if road is not None else f"서울특별시 금천구 가산디지털1로 {n}, 1층 (가산동)"
    lot = lot if lot is not None else f"서울특별시 금천구 가산동 {n}-1"
    return [
        real_id(n, kind), name or f"가상식당 {n}", road, lot, business_type, *status, closed,
        modified.strftime(TIME) if modified else "", updated.strftime(TIME) if updated else "",
        *(xy if xy is not None else ("" if east_m is None else str(east_m), "" if east_m is None else "1")),
    ]


def write_source(path: Path, rows, extra="전화번호"):
    """원본처럼 쓰지 않는 열(전화번호 등)을 함께 둔다. CP949 + surrogateescape."""
    with path.open("w", encoding="cp949", errors="surrogateescape", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow((*prep.FIELDS, extra))
        for row in rows:
            writer.writerow((*row, "02-000-0000"))
    return path


class EastMetersTransformer:
    """X = 기준점에서 동쪽 거리(m), Y는 무시. 결과는 (경도, 위도)."""

    def transform(self, x, y):
        latitude, longitude = prep.CENTER
        # 같은 위도에서 Haversine 거리가 정확히 x m가 되는 경도 차 (표시 거리 = x)
        half = math.asin(math.sin(x / (2 * prep.EARTH_RADIUS_M)) / math.cos(math.radians(latitude)))
        return longitude + math.degrees(2 * half), latitude


BASIS = "서울시 열린데이터광장 담당자 회신 (테스트 합성)"


def manifest_document(path: Path, kind, approved, *, snapshot=SNAPSHOT, collected=COLLECTED, approved_at=APPROVED,
                      basis_type="SUPPLIER_CONFIRMATION", basis_reference=BASIS, approved_by="테스트 검수자",
                      mode="SNAPSHOT"):
    data = path.read_bytes()
    rows = sum(1 for _ in csv.reader(data.decode("cp949", errors="surrogateescape").splitlines())) - 1
    return {
        "manifest_version": real.MANIFEST_VERSION,
        "mode": mode,
        "source": {**real.DATASETS[kind], "source_kind": kind, "license": real.LICENSE,
                   "file_sha256": hashlib.sha256(data).hexdigest(), "file_bytes": len(data), "input_rows": rows,
                   "collected_at": collected.strftime(TIME)},
        "supplier_snapshot": {"at": snapshot.strftime(TIME) if snapshot else None, "basis_type": basis_type,
                              "basis_reference": basis_reference},
        "review": {"approved_by": approved_by, "approved_at": approved_at.strftime(TIME)},
        "approved_ids": list(approved),
    }


def write_manifest(path: Path, document):
    data = json.dumps(document, ensure_ascii=False, indent=2).encode("utf-8")
    path.write_bytes(data)
    return path, hashlib.sha256(data).hexdigest()


def later(days):
    """기준 시각들을 days일 뒤로 옮긴 (스냅샷, 수집, 승인) 묶음."""
    shift = timedelta(days=days)
    return {"snapshot": SNAPSHOT + shift, "collected": COLLECTED + shift, "approved_at": APPROVED + shift}


def initial_document(path: Path, kind, approved, *, collected=COLLECTED, approved_at=APPROVED):
    """공급자 스냅샷 시각 없는 INITIAL 승인 자료 (빈 출처 최초 적재 전용)."""
    return manifest_document(path, kind, approved, snapshot=None, collected=collected, approved_at=approved_at,
                             basis_type=real.INITIAL_BASIS_TYPE, basis_reference=real.INITIAL_BASIS_REFERENCE,
                             mode="INITIAL")
