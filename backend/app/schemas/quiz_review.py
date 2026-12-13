from typing import Literal
from pydantic import BaseModel, ConfigDict, Field
from app.schemas.quiz import QuizAnswerInput


class ReviewStartRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    mode: Literal['wrong', 'saved'] = 'wrong'
    category_code: str | None = Field(default=None, min_length=1, max_length=30)
    question_id: str | None = Field(default=None, min_length=1, max_length=30)


class ReviewSubmitRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    answers: list[QuizAnswerInput] = Field(min_length=1, max_length=20)
