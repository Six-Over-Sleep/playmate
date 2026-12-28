"""LINUX QUEST 요청 스키마. 클라이언트는 입력(명령·힌트·초기화·건너뛰기)만 보내며 점수·성공 여부·시간은 받지 않는다."""
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

Difficulty = Literal["EASY", "NORMAL", "HARD"]
StageId = Field(default=None, pattern=r"^(easy|normal|hard)-[0-9]{2}$")
MAX_COMMAND = 1000


class RunStartRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mode: Literal["STORY", "TIME_ATTACK"]
    difficulty: Difficulty | None = None
    stage_id: str | None = StageId


class CommandRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    command: str = Field(max_length=MAX_COMMAND)
    request_id: UUID


class ActionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request_id: UUID


class PracticeEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["command", "hint", "reset", "skip"]
    text: str | None = Field(default=None, max_length=MAX_COMMAND)

    @model_validator(mode="after")
    def _text_only_for_command(self):
        if self.kind == "command" and self.text is None:
            self.text = ""
        if self.kind != "command":
            self.text = None
        return self

    def as_entry(self) -> dict:
        return {"kind": self.kind, **({"text": self.text} if self.kind == "command" else {})}


class PracticeRequest(BaseModel):
    """비공식 실행: 자유 실습(PRACTICE) 또는 오프라인 스토리/타임어택. 기록·XP 없음."""
    model_config = ConfigDict(extra="forbid")
    mode: Literal["PRACTICE", "STORY", "TIME_ATTACK"]
    difficulty: Difficulty | None = None
    stage_id: str | None = StageId
    history: list[PracticeEntry] = Field(default_factory=list, max_length=300)
    entry: PracticeEntry | None = None
