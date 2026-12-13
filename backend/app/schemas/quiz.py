"""학습실 API 응답 스키마."""
from pydantic import BaseModel, Field


class QuizCategory(BaseModel):
    category_code: str
    category_name: str
    description: str | None = None
    display_order: int
    question_count: int = Field(ge=0)
    can_start: bool
    today_xp: int
    daily_limit: int
    daily_remaining_xp: int
    xp_per_correct: int


class QuizCategoryListResponse(BaseModel):
    items: list[QuizCategory]


from datetime import datetime
from typing import Literal
from pydantic import ConfigDict


class QuizStartRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    category_code: str = Field(min_length=1, max_length=30)


class QuizQuestion(BaseModel):
    question_id: str
    question_order: int
    difficulty: str
    question_text: str
    option_1: str
    option_2: str
    option_3: str
    option_4: str
    selected_answer: int | None = None


class QuizSession(BaseModel):
    session_id: int
    category_code: str
    status: Literal['in_progress', 'completed', 'abandoned']
    total_questions: int
    started_at: datetime
    questions: list[QuizQuestion]


class QuizAnswerInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    question_id: str = Field(min_length=1, max_length=30)
    selected_answer: int = Field(strict=True, ge=1, le=4)


class QuizSubmitRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    answers: list[QuizAnswerInput] = Field(min_length=20, max_length=20)


class QuizResultQuestion(QuizQuestion):
    correct_answer: int
    is_correct: bool
    explanation: str


class QuizResult(BaseModel):
    session_id: int
    category_code: str
    status: Literal['completed']
    total_questions: int
    correct_count: int
    incorrect_count: int
    score: float
    xp_earned: int
    submitted_at: datetime
    questions: list[QuizResultQuestion]
