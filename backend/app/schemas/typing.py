from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt, StrictStr

from app.core.typing_bank import MAX_CODE_LENGTH


class CompleteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    problem_id: StrictStr = Field(min_length=1, max_length=80)
    version: StrictInt = Field(ge=1, le=2_147_483_647)
    difficulty: Literal["EASY", "NORMAL", "HARD"]
    code: StrictStr = Field(min_length=1, max_length=MAX_CODE_LENGTH)
    pasted: StrictBool
