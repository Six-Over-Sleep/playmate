"""접수 순번 기반 코딩 배틀 승패 판정."""

from collections import Counter
from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from app.services.coding_battle_policy import (
    MAX_SUBMISSIONS,
    PENDING_STATUSES,
    CHARGED_STATUSES,
    VALID_STATUSES,
)


@dataclass(frozen=True, slots=True)
class BattleOutcome:
    finish_reason: Literal[
        "ACCEPTED",
        "TIMEOUT",
        "BOTH_EXHAUSTED",
    ]

    winner_member_id: int | None

    winning_accepted_seq: int | None = None


def validate_timestamp(value):
    if (
        not isinstance(value, datetime)
        or value.utcoffset() is None
    ):
        raise ValueError(
            "Timezone-aware timestamp required"
        )


def decide_outcome(
    member_ids,
    attempts,
    *,
    started_at,
    deadline_at,
    now,
) -> BattleOutcome | None:

    """
    결과 확정 가능 시 BattleOutcome 반환.

    아직 경기 중이거나 선행 제출의
    채점이 필요하면 None을 반환한다.

    호출자는 경기 행 잠금을 획득하고
    만료된 채점 예약을 정리해야 한다.
    """

    members = tuple(member_ids)

    if (
        len(members) != 2
        or len(set(members)) != 2
        or any(
            type(member_id) is not int
            or member_id <= 0
            for member_id in members
        )
    ):
        raise ValueError("Invalid battle participants")

    for timestamp in (
        started_at,
        deadline_at,
        now,
    ):
        validate_timestamp(timestamp)

    if deadline_at <= started_at:
        raise ValueError("Invalid battle timeline")

    sequences = set()
    records = []

    # 서버에 저장된 공식 제출 데이터만 사용한다.
    for attempt in attempts:

        member_id = attempt["member_id"]
        sequence = attempt["accepted_seq"]
        status = attempt["judge_status"]
        submitted_at = attempt["submitted_at"]

        if (
            type(member_id) is not int
            or member_id not in members
        ):
            raise ValueError("Unknown participant")

        if (
            type(sequence) is not int
            or sequence <= 0
            or sequence in sequences
        ):
            raise ValueError("Invalid accepted sequence")

        if status not in VALID_STATUSES:
            raise ValueError("Invalid judge status")

        validate_timestamp(submitted_at)

        if not (
            started_at <= submitted_at < deadline_at
        ):
            raise ValueError(
                "Submission outside battle window"
            )

        sequences.add(sequence)
        records.append(attempt)

    if now < started_at:
        return None

    # 채점 완료 시간이 아닌 서버 접수 순번 기준.
    records.sort(
        key=lambda item: item["accepted_seq"]
    )

    charged = Counter()
    pending = Counter()

    for attempt in records:
        member_id = attempt["member_id"]
        status = attempt["judge_status"]

        if status in CHARGED_STATUSES:
            charged[member_id] += 1

        elif status in PENDING_STATUSES:
            pending[member_id] += 1

    # 비정상 DB 상태에서는 결과를 확정하지 않는다.
    for member_id in members:
        if (
            pending[member_id] > 1
            or charged[member_id] + pending[member_id]
            > MAX_SUBMISSIONS
        ):
            raise ValueError("Invalid attempt count")

    # 첫 번째 정답보다 앞선 채점이 남아 있으면 보류.
    for attempt in records:
        status = attempt["judge_status"]

        if status in PENDING_STATUSES:
            return None

        if status == "ACCEPTED":
            return BattleOutcome(
                finish_reason="ACCEPTED",
                winner_member_id=attempt["member_id"],
                winning_accepted_seq=attempt["accepted_seq"],
            )

    # 두 참가자가 유효 제출 기회를 모두 소진.
    if all(
        charged[member_id] >= MAX_SUBMISSIONS
        for member_id in members
    ):
        return BattleOutcome(
            finish_reason="BOTH_EXHAUSTED",
            winner_member_id=None,
        )

    # 필요한 채점이 모두 끝나고 제한 시간이 지났다면 무승부.
    if now >= deadline_at:
        return BattleOutcome(
            finish_reason="TIMEOUT",
            winner_member_id=None,
        )

    return None
