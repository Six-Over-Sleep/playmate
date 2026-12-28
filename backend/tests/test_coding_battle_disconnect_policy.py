from datetime import datetime, timedelta, timezone

import pytest

from app.services.coding_battle_disconnect_policy import (
    decide_disconnect,
)


STARTED = datetime(
    2026, 12, 19,
    tzinfo=timezone.utc,
)

NOW = STARTED + timedelta(seconds=90)
DEADLINE = STARTED + timedelta(seconds=180)

CONNECTED = {"state": "connected"}
UNKNOWN = {"state": "unknown"}


def disconnected(seconds_ago=65, state="expired"):
    at = int(
        (
            NOW - timedelta(seconds=seconds_ago)
        ).timestamp() * 1000
    )

    return {
        "state": state,
        "confirmed_disconnect": True,
        "disconnected_at_ms": at,
        "grace_until_ms": at + 60000,
    }


def decide(first, second, **changes):
    options = {
        "started_at": STARTED,
        "deadline_at": DEADLINE,
        "now": NOW,
        **changes,
    }

    return decide_disconnect(
        [10, 20],
        {
            10: first,
            20: second,
        },
        **options,
    )


@pytest.mark.parametrize(
    "first,second",
    [
        (CONNECTED, CONNECTED),
        (UNKNOWN, CONNECTED),
        (UNKNOWN, disconnected()),
        (disconnected(), UNKNOWN),
        (disconnected(), disconnected(
            10, "reconnecting"
        )),
        (disconnected(
            10, "reconnecting"
        ), CONNECTED),
    ],
)
def test_unresolved_disconnect(first, second):
    assert decide(first, second) is None


def test_first_player_disconnects():
    outcome = decide(
        disconnected(), CONNECTED
    )

    assert outcome.finish_reason == "DISCONNECT"
    assert outcome.winner_member_id == 20
    assert outcome.disconnected_member_id == 10


def test_second_player_disconnects():
    outcome = decide(
        CONNECTED, disconnected()
    )

    assert outcome.finish_reason == "DISCONNECT"
    assert outcome.winner_member_id == 10


def test_both_expired_void_match():
    outcome = decide(
        disconnected(), disconnected()
    )

    assert outcome.finish_reason == "VOID"
    assert outcome.winner_member_id is None
    assert outcome.disconnected_member_id is None


def test_old_match_disconnect_is_ignored():
    assert decide(
        disconnected(120), CONNECTED
    ) is None


def test_countdown_disconnect_is_valid():
    outcome = decide(
        disconnected(92), CONNECTED
    )

    assert outcome.winner_member_id == 20


def test_unconfirmed_grace_expiration():
    assert decide(
        disconnected(59), CONNECTED
    ) is None


def test_exact_grace_boundary():
    outcome = decide(
        disconnected(60), CONNECTED
    )

    assert outcome.winner_member_id == 20


def test_invalid_grace_timestamp():
    state = disconnected()
    state["grace_until_ms"] -= 10000

    assert decide(
        state, CONNECTED
    ) is None


def test_missing_timestamp_is_unknown():
    assert decide(
        {"state": "expired"},
        CONNECTED,
    ) is None


def test_match_before_start():
    assert decide(
        disconnected(),
        CONNECTED,
        now=STARTED - timedelta(seconds=1),
    ) is None


def test_deadline_has_priority():
    assert decide(
        disconnected(),
        CONNECTED,
        now=DEADLINE,
    ) is None


def test_invalid_members():
    with pytest.raises(ValueError):
        decide_disconnect(
            [10, 10],
            {},
            started_at=STARTED,
            deadline_at=DEADLINE,
            now=NOW,
        )


def test_future_disconnect_is_ignored():
    assert decide(
        disconnected(-10), CONNECTED
    ) is None


def test_missing_redis_records_are_safe():
    assert decide_disconnect(
        [10, 20],
        {},
        started_at=STARTED,
        deadline_at=DEADLINE,
        now=NOW,
    ) is None



@pytest.mark.parametrize(
    "confirmation",
    [False, None, 0, 1, "true"],
)
def test_uncertain_disconnect_never_awards_win(
    confirmation,
):
    state = disconnected()
    state["confirmed_disconnect"] = confirmation

    assert decide(state, CONNECTED) is None


def test_legacy_presence_without_confirmation():
    state = disconnected()
    state.pop("confirmed_disconnect")

    assert decide(state, CONNECTED) is None


def test_both_uncertain_expirations_do_not_void_match():
    state = disconnected()
    state["confirmed_disconnect"] = False

    assert decide(state, state) is None
