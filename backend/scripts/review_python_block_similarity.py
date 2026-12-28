"""Code Shuffle 문제 은행 유사도 검토 (작성자용, 코드 실행 없음, O(N²)이므로 운영 경로에서 쓰지 않는다).

bank.similar_pairs(토큰 3-gram, 기준 0.8)에 더해 이름·숫자·문자열만 바꾼 문제와 반복된 설명·해설을 찾는다.
- structure: 변수·함수 이름과 리터럴을 정규화한 코드가 완전히 같은 쌍
- normalized: 정규화한 토큰 3-gram 유사도가 기준 이상인 쌍
- text: 설명 또는 해설의 글자 4-gram 유사도가 기준 이상인 쌍
정규화는 오탐이 생길 수 있으므로 결과를 자동으로 지우지 않고 사람이 학습 목적과 차이를 검토한다.

사용: 프로젝트 루트에서  python -m backend.scripts.review_python_block_similarity [--root 폴더]
"""
from __future__ import annotations

import argparse
import builtins
import io
import keyword
import sys
import tokenize
from pathlib import Path

NORMALIZED_THRESHOLD = 0.8
TEXT_THRESHOLD = 0.6
_BUILTINS = frozenset(dir(builtins))


def normalized_tokens(code: str) -> tuple[str, ...]:
    """이름은 v, 숫자는 0, 문자열은 s로 바꾼 토큰. 키워드·내장 함수·점 뒤 이름(메서드)은 그대로 둔다."""
    result, previous, in_fstring = [], "", 0
    for token in tokenize.generate_tokens(io.StringIO(code + "\n").readline):
        kind, text = token.type, token.string
        name = tokenize.tok_name[kind]
        if name in ("NL", "COMMENT", "ENDMARKER"):
            continue
        if name == "FSTRING_START":
            in_fstring += 1
            text = "f"
        elif name == "FSTRING_END":
            in_fstring -= 1
            text = "/f"
        elif name in ("FSTRING_MIDDLE", "STRING"):
            text = "s"
        elif name == "NUMBER":
            text = "0"
        elif name in ("INDENT", "DEDENT", "NEWLINE"):
            text = name
        elif name == "NAME" and not keyword.iskeyword(text) and text not in _BUILTINS and previous != ".":
            text = "v"
        result.append(text)
        previous = text
    return tuple(result)


def _grams(items, size):
    if len(items) < size:
        return frozenset({tuple(items)})
    return frozenset(tuple(items[i:i + size]) for i in range(len(items) - size + 1))


def _pairs(entries, threshold):
    """(ID, 집합) 목록에서 자카드 유사도가 threshold 이상인 쌍. 크기 차이가 큰 쌍은 계산 없이 건너뛴다."""
    ordered = sorted(entries, key=lambda e: len(e[1]))
    found = []
    for i, (left_id, left) in enumerate(ordered):
        for right_id, right in ordered[i + 1:]:
            if len(left) < threshold * len(right):
                break
            common = len(left & right)
            score = common / (len(left) + len(right) - common)
            if score >= threshold:
                found.append((*sorted((left_id, right_id)), round(score, 3)))
    return sorted(found, key=lambda p: (-p[2], p[0], p[1]))


def review(problems, normalized: float = NORMALIZED_THRESHOLD, text: float = TEXT_THRESHOLD) -> dict[str, list]:
    """id·solution·description·explanation을 가진 문제 목록의 유사 쌍을 종류별로 돌려준다."""
    tokens = [(p.id, normalized_tokens(p.solution)) for p in problems]
    same: dict[tuple, list[str]] = {}
    for pid, value in tokens:
        same.setdefault(value, []).append(pid)
    return {
        "structure": [tuple(ids) for ids in same.values() if len(ids) > 1],
        "normalized": _pairs([(pid, _grams(value, 3)) for pid, value in tokens], normalized),
        "description": _pairs([(p.id, _grams(p.description.replace(" ", ""), 4)) for p in problems], text),
        "explanation": _pairs([(p.id, _grams(p.explanation.replace(" ", ""), 4)) for p in problems], text),
    }


def main(argv: list[str] | None = None) -> int:
    from backend.app.python_block.bank import PROBLEMS_DIR, SIMILARITY_THRESHOLD, load_bank, similar_pairs

    parser = argparse.ArgumentParser(description="Code Shuffle 문제 은행 유사도 검토")
    parser.add_argument("--root", type=Path, default=PROBLEMS_DIR, help="문제 폴더(easy/normal/hard 상위)")
    args = parser.parse_args(argv)
    problems = [p for p in load_bank(args.root).problems.values() if p.active]
    found = {f"similar_pairs({SIMILARITY_THRESHOLD})": similar_pairs(problems)} | review(problems)
    for label, pairs in found.items():
        print(f"{label}: {len(pairs)}건")
        for pair in pairs:
            print("  - " + " ~ ".join(map(str, pair)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
