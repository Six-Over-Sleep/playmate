from typing import Literal
from uuid import UUID
from pydantic import BaseModel, ConfigDict, Field

class RunStartRequest(BaseModel):
    model_config=ConfigDict(extra="forbid")
    difficulty: Literal["easy","medium","hard"]
    request_id: UUID

class SubmissionRequest(BaseModel):
    model_config=ConfigDict(extra="forbid")
    question_id: int = Field(gt=0,le=9223372036854775807)
    selected: Literal["A","B","C","D"] | None
    request_id: UUID

class AdvanceRequest(BaseModel):
    model_config=ConfigDict(extra="forbid")
    question_id: int = Field(gt=0,le=9223372036854775807)
