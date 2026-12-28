"""Pyodide 실행 결과 기반 코딩 배틀 채점."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


CASE_COUNTS = {
    1: (2, 5),
    3: (3, 7),
    5: (3, 10),
}

RunnerStatus = Literal[
    "ok",
    "syntax_error",
    "runtime_error",
    "invalid_input",
    "output_limit",
    "timeout",
    "init_timeout",
    "init_error",
    "worker_error",
    "cancelled",
]

SYSTEM_STATUSES = {
    "invalid_input",
    "init_timeout",
    "init_error",
    "worker_error",
}

STATUS_MAPPING = {
    "syntax_error": "SYNTAX_ERROR",
    "runtime_error": "RUNTIME_ERROR",
    "output_limit": "OUTPUT_LIMIT",
    "timeout": "TIME_LIMIT",
}


class BrowserCaseResult(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        strict=True,
    )

    case_index: int = Field(ge=0, le=12)
    status: RunnerStatus
    stdout: str = Field(max_length=32768)


class BrowserJudgeReport(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        strict=True,
    )

    results: list[BrowserCaseResult] = Field(
        min_length=1,
        max_length=13,
    )


def normalize_output(value: str) -> str:
    """줄바꿈과 마지막 공백만 정규화한다."""
    return (
        value.replace("\r\n", "\n")
        .replace("\r", "\n")
        .rstrip(" \t\n\v\f")
    )


def _get_cases(snapshot: dict) -> list[dict]:
    """DB에 저장된 경기 스냅샷에서 TC를 조회한다."""
    try:
        problem = snapshot["problem"]

        public = problem["public_payload"]["public_tests"]
        hidden = problem["answer_key"]["hidden_tests"]

        expected = CASE_COUNTS[problem["difficulty"]]

        if not isinstance(public, list):
            raise ValueError("Invalid public cases")

        if not isinstance(hidden, list):
            raise ValueError("Invalid hidden cases")

        if (len(public), len(hidden)) != expected:
            raise ValueError("Invalid case counts")

        cases = public + hidden

        for case in cases:
            if not isinstance(case["input"], str):
                raise ValueError("Invalid case input")

            if not isinstance(case["output"], str):
                raise ValueError("Invalid case output")

            if len(case["input"]) > 16000:
                raise ValueError("Case input too large")

        return cases

    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(
            "Invalid coding battle snapshot"
        ) from exc


def build_judge_inputs(snapshot: dict) -> list[dict]:
    """브라우저에는 입력값만 전달하고 정답은 제외한다."""
    return [
        {
            "case_index": index,
            "input": case["input"],
        }
        for index, case in enumerate(
            _get_cases(snapshot)
        )
    ]


def evaluate_browser_results(
    snapshot: dict,
    report: BrowserJudgeReport,
) -> dict:
    """클라이언트 출력과 서버의 기대 출력값을 비교한다."""
    cases = _get_cases(snapshot)
    results = report.results

    if len(results) != len(cases):
        raise ValueError("Invalid result count")

    indices = [
        result.case_index
        for result in results
    ]

    if indices != list(range(len(cases))):
        raise ValueError("Invalid case order")

    def verdict(
        status: str,
        passed: int = 0,
        charge: bool = True,
    ) -> dict:
        return {
            "judge_status": status,
            "is_correct": (
                status == "ACCEPTED"
                if charge else None
            ),
            "passed_count": passed,
            "total_count": len(cases),
            "charge_attempt": charge,
        }

    if any(
        result.status in SYSTEM_STATUSES
        for result in results
    ):
        return verdict(
            "SYSTEM_ERROR",
            charge=False,
        )

    if any(
        result.status == "cancelled"
        for result in results
    ):
        return verdict(
            "CANCELLED",
            charge=False,
        )

    passed = 0
    first_failure = None

    for case, result in zip(cases, results):
        if result.status != "ok":
            failure = STATUS_MAPPING[result.status]

            if first_failure is None:
                first_failure = failure

            continue

        if normalize_output(
            result.stdout
        ) == normalize_output(case["output"]):
            passed += 1
        elif first_failure is None:
            first_failure = "WRONG_ANSWER"

    return verdict(
        first_failure or "ACCEPTED",
        passed=passed,
    )