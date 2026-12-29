"""Public request contracts. No client-supplied result, time, score or XP."""
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt, StrictStr


class StrictRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")


class TypingStart(StrictRequest):
    request_id: UUID
    difficulty: Literal["EASY", "NORMAL", "HARD"]
    problem_id: StrictStr = Field(min_length=1, max_length=80)
    version: StrictInt = Field(ge=1, le=2_147_483_647)


class MazeStart(StrictRequest):
    request_id: UUID
    difficulty: Literal["BEGINNER", "INTERMEDIATE", "ADVANCED"]


class TypingFinish(StrictRequest):
    request_id: UUID
    code: StrictStr = Field(max_length=8192)
    pasted: StrictBool


class MazeEvent(StrictRequest):
    problem_id: StrictStr = Field(min_length=1, max_length=80)
    answer: StrictStr = Field(min_length=1, max_length=64)


class MazeFinish(StrictRequest):
    request_id: UUID
    events: list[MazeEvent] = Field(min_length=1, max_length=128)
