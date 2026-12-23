"""Code Shuffle 문제 은행 정적 검증 (테스트 아님, 작성자·CI용, DB·네트워크 불필요).

검사: JSON 파싱, 필수 필드·타입, 난이도·주제, 블록 수, key 중복, 들여쓰기·탭, 허용 정답 순열·중복,
정답 코드 일치, ast.parse 문법, 섞기 가능 여부, 크기 제한, 문제 ID·정답 코드 중복, 유사 문제(경고).

이 도구는 문제 코드를 **실행하지 않는다.** ast.parse는 문법만 확인하므로 의미가 맞는지,
expected_output이 실제 출력과 같은지, 빠진 복수 정답이 없는지는 사람이 검토해야 한다.

사용: 프로젝트 루트에서  python -m backend.scripts.validate_python_block_problems [--root 폴더] [--similarity 0.8]
종료 코드: 0 통과, 1 검증 오류
"""

import argparse
import sys
from collections import Counter
from pathlib import Path


def main(argv: list[str] | None = None) -> int:
    from backend.app.python_block.bank import (
        PROBLEMS_DIR,
        SIMILARITY_THRESHOLD,
        ProblemBankError,
        load_bank,
        similar_pairs,
    )

    parser = argparse.ArgumentParser(description="Code Shuffle 문제 은행 정적 검증")
    parser.add_argument("--root", type=Path, default=PROBLEMS_DIR, help="문제 폴더(easy/normal/hard 상위)")
    parser.add_argument("--similarity", type=float, default=SIMILARITY_THRESHOLD, help="유사 문제 경고 기준(0~1)")
    args = parser.parse_args(argv)

    try:
        bank = load_bank(args.root)
    except ProblemBankError as exc:
        print(f"FAIL: 검증 오류 {len(exc.errors)}건")
        for line in exc.errors:
            print(f"  - {line}")
        return 1

    problems = list(bank.problems.values())
    active = [p for p in problems if p.active]
    print(f"OK: 파일 {len(bank.files)}개, 문제 {len(problems)}개 (출제 가능 {len(active)}, retired {len(problems) - len(active)})")
    for difficulty, count in bank.counts().items():
        print(f"  {difficulty}: {count}")
    topics = Counter(p.topic for p in active)
    print("  주제: " + ", ".join(f"{topic} {count}" for topic, count in sorted(topics.items())))

    multi = [p.id for p in active if len(p.answers) > 1]
    duplicate_blocks = [p.id for p in active if len({b.canon for b in p.blocks}) < len(p.blocks)]
    multiline = [p.id for p in active if any("\n" in b.code for b in p.blocks)]
    print(f"  복수 정답 문제 {len(multi)}개: {', '.join(multi) or '-'}")
    print(f"  동일 블록 포함 문제 {len(duplicate_blocks)}개: {', '.join(duplicate_blocks) or '-'}")
    print(f"  여러 줄 블록 포함 문제 {len(multiline)}개: {', '.join(multiline) or '-'}")

    pairs = similar_pairs(active, args.similarity)
    if pairs:
        print(f"WARN: 유사 문제 {len(pairs)}쌍(기준 {args.similarity})")
        for left, right, score in pairs:
            print(f"  - {left} ~ {right}: {score}")

    print("NOTE: ast.parse는 문법만 확인합니다. expected_output·의미·빠진 복수 정답은 사람이 검토하세요.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
