"""Code Shuffle(python-block) 요청·응답 스키마.

요청: 클라이언트는 난이도·재도전 대상·request_id·제출 순서만 보낸다. 알 수 없는 필드(member_id, score, xp,
is_ranked, snapshot 등)는 extra="forbid"로 422 거부한다.
응답: 공개해도 되는 필드만 명시한 화이트리스트 모델. 진행 중에는 정답·해설·내부 key·스냅샷을 담을 필드가 없다.
"""
from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StrictStr, StringConstraints

Difficulty = Literal["EASY", "NORMAL", "HARD"]
BIGINT_MAX = 9_223_372_036_854_775_807
MAX_ORDER_ITEMS = 15
MAX_ID_LENGTH = 32  # 공개 ID는 12자. 형식 판정은 서버 판정 모듈이 하고, 여기서는 크기만 제한한다.

BlockId = Annotated[StrictStr, StringConstraints(max_length=MAX_ID_LENGTH)]


class RunStartRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    difficulty: Difficulty
    retry_of: int | None = Field(default=None, gt=0, le=BIGINT_MAX)


class SubmissionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request_id: UUID
    order: list[BlockId] = Field(min_length=1, max_length=MAX_ORDER_ITEMS)


class _Out(BaseModel):
    model_config = ConfigDict(extra="ignore")


class HintOut(_Out):
    run_id: int
    level: Literal[1, 2]
    text: str = Field(min_length=1, max_length=120)


class BlockOut(_Out):
    id: str
    indent: int
    code: str


class ProblemOut(_Out):
    problem_id: str
    difficulty: Difficulty
    topic: str
    title: str
    description: str
    blocks: list[BlockOut]


class RunOut(_Out):
    run_id: int
    difficulty: Difficulty
    is_ranked: bool
    run_status: Literal["RUNNING", "CLEARED", "FAILED", "EXPIRED", "ABANDONED"]
    attempts_used: int
    max_attempts: int
    remaining_attempts: int
    time_limit_ms: int
    started_at: datetime
    deadline_at: datetime
    server_now: datetime
    remaining_ms: int
    finished_at: datetime | None
    score: int | None
    xp_status: Literal["AWARDED", "INELIGIBLE", "DAILY_LIMIT", "ALREADY", "UNAVAILABLE"] | None
    xp_awarded: int
    problem: ProblemOut


class StartOut(_Out):
    created: bool
    run: RunOut


class CurrentRunOut(_Out):
    run: RunOut | None
    expired_run_id: int | None


class SubmissionOut(_Out):
    attempt_no: int
    correct: bool
    replayed: bool
    run: RunOut


class AttemptOut(_Out):
    attempt_no: int
    correct: bool
    order: list[str]


class RevealOut(_Out):
    solution: str
    expected_output: str
    explanation: str
    answer_order: list[str]
    accepted_answer_count: int


class ResultOut(_Out):
    run: RunOut
    attempts: list[AttemptOut]
    reveal: RevealOut


class DifficultyOut(_Out):
    difficulty: Difficulty
    time_limit_ms: int
    xp_amount: int | None
    problem_count: int


class ConfigOut(_Out):
    available: bool
    can_start: bool
    reason: str | None
    reason_message: str | None
    xp_available: bool
    xp_reason: str | None
    score_policy_version: int
    max_attempts: int
    daily_xp_limit: int | None
    difficulties: list[DifficultyOut]


# ---------------------------------------------------------------- 개인 기록·랭킹
DifficultyFilter = Literal["ALL", "EASY", "NORMAL", "HARD"]
ModeFilter = Literal["ALL", "RANKED", "PRACTICE"]
RECORDS_LIMIT_DEFAULT = 20
RECORDS_LIMIT_MAX = 50


class StatsOut(_Out):
    finished_count: int
    cleared_count: int
    failed_count: int
    expired_count: int
    abandoned_count: int
    clear_rate: float
    best_score: int | None
    fastest_clear_ms: int | None
    submission_count: int
    correct_submission_count: int
    submission_accuracy: float
    xp_awarded: int


class RankedStatsOut(StatsOut):
    total_score: int  # 누적 공식 점수(랭킹과 같은 기준). 연습·전체에는 두지 않는다


class RecordSummaryOut(_Out):
    all: StatsOut
    ranked: RankedStatsOut
    practice: StatsOut


class ProgressItemOut(_Out):
    difficulty: Difficulty
    active_count: int
    attempted_count: int
    cleared_count: int
    remaining_count: int


class ProgressOut(_Out):
    available: bool
    reason: str | None
    reason_message: str | None
    difficulties: list[ProgressItemOut]


class RecordRunOut(_Out):
    run_id: int
    problem_id: str
    difficulty: Difficulty
    is_ranked: bool
    run_status: Literal["CLEARED", "FAILED", "EXPIRED", "ABANDONED"]
    attempts_used: int
    score: int
    duration_ms: int
    xp_status: Literal["AWARDED", "INELIGIBLE", "DAILY_LIMIT", "ALREADY", "UNAVAILABLE"]
    xp_awarded: int
    finished_at: datetime
    score_policy_version: int


class RecordRunsOut(_Out):
    items: list[RecordRunOut]
    total: int
    limit: int
    offset: int


class RecordsOut(_Out):
    difficulty: DifficultyFilter
    mode: ModeFilter
    score_policy_version: int
    summary: RecordSummaryOut
    progress: ProgressOut
    runs: RecordRunsOut


class RankingItemOut(_Out):
    rank: int
    nickname: str
    total_score: int
    cleared_count: int
    best_score: int
    is_me: bool


class RankingsOut(_Out):
    difficulty: DifficultyFilter
    score_policy_version: int
    total_participants: int
    items: list[RankingItemOut]
    me: RankingItemOut | None
