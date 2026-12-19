"""코딩 배틀 공개 데이터 응답 스키마."""

from typing import Literal

from pydantic import BaseModel, ConfigDict


class PublicTestCase(BaseModel):
    model_config = ConfigDict(extra="ignore")

    input: str
    output: str


class PublicCodingProblem(BaseModel):
    model_config = ConfigDict(extra="ignore")

    question_id: int
    difficulty: Literal["easy", "normal", "hard"]

    title: str
    description: str
    input_description: str
    output_description: str
    constraints: str
    starter_code: str

    public_tests: list[PublicTestCase]