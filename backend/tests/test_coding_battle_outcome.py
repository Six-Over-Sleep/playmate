from datetime import datetime, timedelta, timezone

import pytest

from app.services.coding_battle_outcome import (
    BattleOutcome,
    decide_outcome,
)


START = datetime(
    2026, 1, 1, 0, 0,
    tzinfo=timezone.utc,
)

DEADLINE = START + timedelta(seconds=180)
NOW = START + timedelta(seconds=60)

MEMBERS = (10, 20)


def attempt(
    sequence,
    member_id,
    status,
    submitted_at=None,
):
    return {
        "accepted_seq": sequence,
        "member_id": member_id,
        "judge_status": status,
        "submitted_at": (
            submitted_at
            if submitted_at is not None
            else START + timedelta(seconds=sequence)
        ),
    }


def decide(records, now=NOW, members=MEMBERS):
    return decide_outcome(
        members,
        records,
        started_at=START,
        deadline_at=DEADLINE,
        now=now,
    )


def test_no_submissions():
    assert decide([]) is None


def test_countdown():
    assert decide(
        [],
        now=START - timedelta(seconds=1),
    ) is None


def test_earliest_correct_submission_wins():
    # DB 조회 순서가 뒤섞여도 접수 순번을 사용한다.
    result = decide([
        attempt(2, 20, "ACCEPTED"),
        attempt(1, 10, "ACCEPTED"),
    ])

    assert result == BattleOutcome(
        "ACCEPTED", 10, 1
    )


def test_same_timestamp_uses_sequence():
    result = decide([
        attempt(2, 20, "ACCEPTED", START),
        attempt(1, 10, "ACCEPTED", START),
    ])

    assert result.winner_member_id == 10
    assert result.winning_accepted_seq == 1


@pytest.mark.parametrize(
    "pending_status",
    ["QUEUED", "RUNNING"],
)
def test_earlier_pending_blocks_later_correct(
    pending_status,
):
    assert decide([
        attempt(1, 10, pending_status),
        attempt(2, 20, "ACCEPTED"),
    ]) is None


@pytest.mark.parametrize(
    "status",
    [
        "WRONG_ANSWER",
        "SYNTAX_ERROR",
        "RUNTIME_ERROR",
        "TIME_LIMIT",
        "MEMORY_LIMIT",
        "OUTPUT_LIMIT",
        "SYSTEM_ERROR",
        "CANCELLED",
    ],
)
def test_earlier_failure_allows_later_correct(
    status,
):
    assert decide([
        attempt(1, 10, status),
        attempt(2, 20, "ACCEPTED"),
    ]) == BattleOutcome(
        "ACCEPTED", 20, 2
    )


def test_later_pending_does_not_block_winner():
    assert decide([
        attempt(1, 10, "ACCEPTED"),
        attempt(2, 20, "RUNNING"),
    ]) == BattleOutcome(
        "ACCEPTED", 10, 1
    )


def test_single_player_exhausted():
    records = [
        attempt(index, 10, "WRONG_ANSWER")
        for index in range(1, 4)
    ]

    assert decide(records) is None


def test_both_players_exhausted():
    records = [
        attempt(index, 10, "WRONG_ANSWER")
        for index in range(1, 4)
    ] + [
        attempt(index, 20, "RUNTIME_ERROR")
        for index in range(4, 7)
    ]

    assert decide(records) == BattleOutcome(
        "BOTH_EXHAUSTED", None
    )


def test_system_errors_do_not_count_as_exhaustion():
    records = [
        attempt(index, 10, "SYSTEM_ERROR")
        for index in range(1, 10)
    ] + [
        attempt(index, 20, "SYSTEM_ERROR")
        for index in range(10, 19)
    ]

    assert decide(records) is None


def test_timeout_without_submissions():
    assert decide(
        [],
        now=DEADLINE,
    ) == BattleOutcome(
        "TIMEOUT", None
    )


def test_timeout_with_wrong_answers():
    assert decide([
        attempt(1, 10, "WRONG_ANSWER"),
        attempt(2, 20, "SYNTAX_ERROR"),
    ], now=DEADLINE) == BattleOutcome(
        "TIMEOUT", None
    )


def test_timeout_waits_for_pending_submission():
    assert decide([
        attempt(1, 10, "RUNNING"),
    ], now=DEADLINE) is None


def test_timeout_waits_for_earlier_pending_candidate():
    assert decide([
        attempt(1, 10, "RUNNING"),
        attempt(2, 20, "ACCEPTED"),
    ], now=DEADLINE) is None


def test_pre_deadline_correct_result_after_timeout():
    assert decide([
        attempt(
            1,
            10,
            "ACCEPTED",
            DEADLINE - timedelta(microseconds=1),
        ),
    ], now=DEADLINE + timedelta(seconds=20)) == (
        BattleOutcome("ACCEPTED", 10, 1)
    )


def test_expired_pending_resolves_timeout():
    assert decide([
        attempt(1, 10, "SYSTEM_ERROR"),
    ], now=DEADLINE) == BattleOutcome(
        "TIMEOUT", None
    )


def test_accepted_has_priority_over_exhaustion():
    records = [
        attempt(1, 10, "WRONG_ANSWER"),
        attempt(2, 20, "WRONG_ANSWER"),
        attempt(3, 10, "WRONG_ANSWER"),
        attempt(4, 20, "WRONG_ANSWER"),
        attempt(5, 10, "ACCEPTED"),
        attempt(6, 20, "WRONG_ANSWER"),
    ]

    assert decide(records) == BattleOutcome(
        "ACCEPTED", 10, 5
    )


def test_duplicate_sequence_rejected():
    with pytest.raises(
        ValueError,
        match="Invalid accepted sequence",
    ):
        decide([
            attempt(1, 10, "ACCEPTED"),
            attempt(1, 20, "ACCEPTED"),
        ])


def test_unknown_participant_rejected():
    with pytest.raises(
        ValueError,
        match="Unknown participant",
    ):
        decide([
            attempt(1, 999, "ACCEPTED"),
        ])


def test_invalid_judge_status_rejected():
    with pytest.raises(
        ValueError,
        match="Invalid judge status",
    ):
        decide([
            attempt(1, 10, "UNKNOWN"),
        ])


def test_submission_at_deadline_rejected():
    with pytest.raises(
        ValueError,
        match="Submission outside battle window",
    ):
        decide([
            attempt(
                1, 10, "ACCEPTED", DEADLINE
            ),
        ])


def test_submission_before_start_rejected():
    with pytest.raises(
        ValueError,
        match="Submission outside battle window",
    ):
        decide([
            attempt(
                1,
                10,
                "ACCEPTED",
                START - timedelta(seconds=1),
            ),
        ])


def test_multiple_pending_for_same_player_rejected():
    with pytest.raises(
        ValueError,
        match="Invalid attempt count",
    ):
        decide([
            attempt(1, 10, "RUNNING"),
            attempt(2, 10, "QUEUED"),
        ])


def test_four_charged_attempts_rejected():
    with pytest.raises(
        ValueError,
        match="Invalid attempt count",
    ):
        decide([
            attempt(index, 10, "WRONG_ANSWER")
            for index in range(1, 5)
        ])


@pytest.mark.parametrize(
    "members",
    [
        (),
        (10,),
        (10, 10),
        (10, 20, 30),
        (0, 20),
    ],
)
def test_invalid_participants(members):
    with pytest.raises(
        ValueError,
        match="Invalid battle participants",
    ):
        decide([], members=members)


def test_naive_timestamp_rejected():
    with pytest.raises(
        ValueError,
        match="Timezone-aware timestamp required",
    ):
        decide([], now=NOW.replace(tzinfo=None))


def test_invalid_timeline_rejected():
    with pytest.raises(
        ValueError,
        match="Invalid battle timeline",
    ):
        decide_outcome(
            MEMBERS,
            [],
            started_at=START,
            deadline_at=START,
            now=NOW,
        )
