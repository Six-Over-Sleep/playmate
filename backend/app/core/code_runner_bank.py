"""CODE RUNNER 문제은행(이슈 #292). 프론트와 공유하는 shared/codeRunnerBank.json 을 서버 시작 시 한 번만 읽는다.

문제·맵·구간·정답 결과표는 모두 JSON에 있고, 서버는 결과표에서 찾기만 한다(런타임 Python 실행 없음).
XP 지급량은 여기 없고 xp_award_policies 의 '<SOURCE_TYPE>_<난이도>' 행에서 읽는다(082).
"""
import json
import sys
from pathlib import Path

# app.* / backend.app.* 어느 경로로 import해도 같은 모듈을 써서 JSON을 한 번만 읽는다(anonymous_message_dm과 같은 방식).
sys.modules["backend.app.core.code_runner_bank"] = sys.modules[__name__]
sys.modules["app.core.code_runner_bank"] = sys.modules[__name__]

BANK = json.loads(
    (Path(__file__).resolve().parents[3] / "shared" / "codeRunnerBank.json").read_text(encoding="utf-8")
)
SOURCE_TYPE = BANK["sourceType"]
SKILL_CATEGORY = BANK["skillCategory"]
DIFFICULTIES = tuple(BANK["levels"])

# 난이도별: 구간 칸 수 순서, 문제 ID -> (칸 수, 정답 집합)
_LEVELS = {
    key: (
        tuple(steps for _, steps in level["segments"]),
        {p["id"]: (p["steps"], frozenset(p["accepted"])) for p in level["problems"]},
    )
    for key, level in BANK["levels"].items()
}
# 요청 크기 상한도 문제은행에서 정한다.
MAX_SEGMENTS = max(len(segments) for segments, _ in _LEVELS.values())
MAX_PROBLEM_ID_LENGTH = max(len(pid) for _, problems in _LEVELS.values() for pid in problems)
MAX_ANSWER_LENGTH = max(len(c) for candidates in BANK["candidates"].values() for c in candidates)


def policy_key(difficulty: str) -> str:
    return f"{SOURCE_TYPE}_{difficulty}"


def event_key(difficulty: str) -> str:
    return f"{SOURCE_TYPE}:{difficulty}"


EVENT_KEYS = [event_key(d) for d in DIFFICULTIES]
# 마이페이지 XP 내역 라벨(activity_label). 프론트가 서버 라벨을 먼저 쓰므로 문제은행을 번들에 넣지 않아도 된다.
ACTIVITY_LABELS = {policy_key(key): f"CODE RUNNER {name} 최초 클리어" for key, name in BANK["difficultyNames"].items()}


def with_activity_labels(rows):
    """XP 내역 행 중 CODE RUNNER 행에 라벨을 채운다(이미 라벨이 있으면 그대로)."""
    for row in rows:
        if not row.get("activity_label") and row.get("activity_type") in ACTIVITY_LABELS:
            row["activity_label"] = ACTIVITY_LABELS[row["activity_type"]]
    return rows


class GradeError(ValueError):
    """클리어 제출이 문제은행과 맞지 않음."""


def grade(difficulty: str, answers: list[tuple[str, str]]) -> None:
    """(문제 ID, 답) 목록이 해당 난이도 미로를 처음부터 끝까지 정답으로 통과하는지 검사한다."""
    level = _LEVELS.get(difficulty)
    if level is None:
        raise GradeError("알 수 없는 난이도입니다.")
    segments, problems = level
    if len(answers) != len(segments):
        raise GradeError("구간 수만큼 답을 제출해야 합니다.")
    if len({pid for pid, _ in answers}) != len(answers):
        raise GradeError("같은 문제를 두 번 제출할 수 없습니다.")
    for (pid, answer), steps in zip(answers, segments):
        problem = problems.get(pid)
        if problem is None or problem[0] != steps:
            raise GradeError("미로 구간에 맞지 않는 문제입니다.")
        if answer not in problem[1]:
            raise GradeError("정답이 아닌 답이 있습니다.")
