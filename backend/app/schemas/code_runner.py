"""CODE RUNNER 요청 스키마(이슈 #292). 길이 상한은 문제은행에서 정한다."""
from pydantic import BaseModel, ConfigDict, Field

from app.core.code_runner_bank import DIFFICULTIES, MAX_ANSWER_LENGTH, MAX_PROBLEM_ID_LENGTH, MAX_SEGMENTS


class ClearAnswer(BaseModel):
    model_config = ConfigDict(extra="forbid")
    problem_id: str = Field(min_length=1, max_length=MAX_PROBLEM_ID_LENGTH)
    answer: str = Field(min_length=1, max_length=MAX_ANSWER_LENGTH)


class ClearRequest(BaseModel):
    """미로 구간 순서대로 (문제 ID, 답). 점수·XP는 받지 않는다."""
    model_config = ConfigDict(extra="forbid")
    difficulty: str = Field(min_length=1, max_length=max(map(len, DIFFICULTIES)))
    answers: list[ClearAnswer] = Field(min_length=1, max_length=MAX_SEGMENTS)
