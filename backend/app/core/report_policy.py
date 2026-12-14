"""신고·차단 정책 값. 프론트와 같은 shared/reportPolicy.json을 읽는다(#213 추가 개발)."""
import json
from pathlib import Path

CONTRACT = json.loads(
    (Path(__file__).resolve().parents[3] / "shared" / "reportPolicy.json").read_text(encoding="utf-8")
)
REASON_CODES = tuple(item["code"] for item in CONTRACT["reasons"])
DETAIL_MAX_LENGTH = CONTRACT["detailMaxLength"]
SNAPSHOT_MAX_LENGTH = CONTRACT["snapshotMaxLength"]
DAILY_LIMIT = CONTRACT["dailyLimit"]
ADMIN_PAGE_SIZE = CONTRACT["adminPageSize"]
BLOCK_LIST_LIMIT = CONTRACT["blockListLimit"]
