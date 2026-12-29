"""연습 전용 문구. 전체 활성 문제를 검사하며 런타임에서는 오류가 있는 항목만 제외한다."""
from __future__ import annotations

import logging
import threading
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Mapping

from .bank import DIFFICULTY_DIRS, ID_PATTERN, get_bank, parse_bank_json

ROOT = Path(__file__).with_name("hints")
logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Hint:
    version: int
    texts: tuple[str, str]


@dataclass(frozen=True)
class HintBank:
    entries: Mapping[tuple[str, int, str], Hint]
    errors: tuple[str, ...]


def _parse(row, problem, folder):
    if set(row) != {"problem_id", "problem_version", "problem_hash", "hint_version", "levels"}:
        raise ValueError("fields")
    if not problem or not problem.active or DIFFICULTY_DIRS[problem.difficulty] != folder:
        raise ValueError("inactive, unknown or wrong difficulty")
    if type(row["problem_version"]) is not int or row["problem_version"] != problem.version:
        raise ValueError("problem_version")
    if row["problem_hash"] != problem.content_hash:
        raise ValueError("problem_hash")
    if type(row["hint_version"]) is not int or row["hint_version"] < 1:
        raise ValueError("hint_version")
    levels = row["levels"]
    if not isinstance(levels, list) or len(levels) != 2:
        raise ValueError("levels")
    texts = []
    for number, item in enumerate(levels, 1):
        if not isinstance(item, dict) or set(item) != {"level", "text"}:
            raise ValueError("level fields")
        if type(item["level"]) is not int or item["level"] != number:
            raise ValueError("level")
        text = item["text"]
        if (not isinstance(text, str) or not 1 <= len(text) <= 120 or text.strip() != text
                or not text.isprintable() or "<" in text or ">" in text or text in texts):
            raise ValueError("text")
        texts.append(text)
    return Hint(row["hint_version"], (texts[0], texts[1]))


def load_hints(root: Path = ROOT, *, require_all: bool = True, strict: bool = True) -> HintBank:
    bank = get_bank()
    expected = {p.id for p in bank.problems.values() if p.active} if require_all else set()
    errors = []
    seen = set()
    valid = {}
    for folder in DIFFICULTY_DIRS.values():
        directory = root / folder
        try:
            if root.is_symlink() or directory.is_symlink():
                raise OSError
            files = sorted(directory.iterdir())
        except OSError:
            errors.append(f"{folder}: inaccessible")
            continue
        for path in files:
            if path.suffix != ".json":
                continue
            location = f"{folder}/{path.name}"
            try:
                if path.is_symlink() or not path.is_file() or path.stat().st_size > 1024 * 1024:
                    raise ValueError
                doc = parse_bank_json(path.read_text(encoding="utf-8"))
                if (not isinstance(doc, dict) or set(doc) != {"schema_version", "hints"}
                        or type(doc["schema_version"]) is not int or doc["schema_version"] != 1
                        or not isinstance(doc["hints"], list) or not doc["hints"]):
                    raise ValueError
            except (OSError, ValueError, RecursionError):
                errors.append(f"{location}: unreadable or invalid document")
                continue
            for index, row in enumerate(doc["hints"]):
                ref = f"{location}[{index}]"
                pid = row.get("problem_id") if isinstance(row, dict) else None
                if not isinstance(pid, str) or not ID_PATTERN.fullmatch(pid):
                    errors.append(f"{ref}: problem_id")
                    continue
                if pid in seen:
                    valid.pop(pid, None)
                    errors.append(f"{ref}: duplicate {pid}")
                    continue
                seen.add(pid)
                problem = bank.get(pid)
                try:
                    hint = _parse(row, problem, folder)
                except ValueError as exc:
                    errors.append(f"{ref}: {exc}")
                    continue
                valid[pid] = ((pid, problem.version, problem.content_hash), hint)
    if missing := expected - valid.keys():
        errors.append(f"missing {len(missing)}: {sorted(missing)[:10]}")
    if strict and errors:
        raise ValueError("; ".join(errors))
    return HintBank(MappingProxyType(dict(valid.values())), tuple(errors))


_lock = threading.Lock()
_cache: HintBank | None = None


def get_hints() -> HintBank:
    global _cache
    with _lock:
        if _cache is None:
            try:
                _cache = load_hints(strict=False)
            except Exception as exc:
                # 선택 기능의 초기화 실패가 경기 만료 처리를 가로막지 않게 한다.
                _cache = HintBank(MappingProxyType({}), (type(exc).__name__,))
            if _cache.errors:
                logger.warning("python-block hints: %d errors %r", len(_cache.errors), _cache.errors[:10])
        return _cache


def clear_cache() -> None:
    global _cache
    with _lock:
        _cache = None
