"""코딩 배틀 서버 내부 문제 처리 로직."""

from app.repositories import coding_battle_repository
from app.schemas.coding_battle import PublicCodingProblem


DB_DIFFICULTIES = {
    1: "easy",
    3: "normal",
    5: "hard",
}


def build_public_problem(
    rules_snapshot: dict,
) -> PublicCodingProblem:
    """서버 전용 스냅샷에서 공개 가능한 필드만 반환한다."""

    problem = rules_snapshot["problem"]
    payload = problem["public_payload"]

    return PublicCodingProblem(
        question_id=problem["question_id"],
        difficulty=DB_DIFFICULTIES[problem["difficulty"]],
        title=payload["title"],
        description=problem["prompt"],
        input_description=payload["input_description"],
        output_description=payload["output_description"],
        constraints=payload["constraints"],
        starter_code=payload["starter_code"],
        public_tests=payload["public_tests"],
    )


def prepare_match_problem(
    cursor,
    difficulty: str,
) -> dict:
    """경기 생성에 사용할 서버 전용 문제를 준비한다."""

    selected = coding_battle_repository.select_random_problem(
        cursor,
        difficulty,
    )

    if selected is None:
        raise LookupError("No published coding problem available")

    return selected