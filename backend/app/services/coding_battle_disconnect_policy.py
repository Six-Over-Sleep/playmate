"""서버 접속 기록 기반 코딩 배틀 이탈 판정."""

from dataclasses import dataclass
from datetime import timedelta
from typing import Literal

from app.services.coding_battle_outcome import (
    validate_timestamp,
)

from app.services.coding_battle_presence import (
    RECONNECT_GRACE_SECONDS,
)


COUNTDOWN_SECONDS = 3


@dataclass(frozen=True, slots=True)
class DisconnectOutcome:
    finish_reason: Literal["DISCONNECT", "VOID"]
    winner_member_id: int | None
    disconnected_member_id: int | None = None


def classify_presence(
    presence,
    *,
    earliest_ms,
    now_ms,
):
    if not isinstance(presence, dict):
        return "unknown"

    state = presence.get("state")

    if state == "connected":
        return state

    if state not in {"reconnecting", "expired"}:
        return "unknown"

    # Lease 만료만으로 서버 장애와 사용자 이탈을
    # 구분할 수 없으므로 승패 확정을 보류한다.
    if presence.get("confirmed_disconnect") is not True:
        return "unknown"

    disconnected_at = presence.get(
        "disconnected_at_ms"
    )

    grace_until = presence.get(
        "grace_until_ms"
    )

    if (
        type(disconnected_at) is not int
        or type(grace_until) is not int
        or disconnected_at < earliest_ms
        or disconnected_at > now_ms
        or grace_until != (
            disconnected_at
            + RECONNECT_GRACE_SECONDS * 1000
        )
    ):
        # 이전 경기 기록 또는 불완전한 접속 정보.
        return "unknown"

    if state == "expired" and grace_until <= now_ms:
        return "expired"

    # 시간 차이가 있거나 아직 유예기간이면 보류한다.
    return "reconnecting"


def decide_disconnect(
    member_ids,
    presence,
    *,
    started_at,
    deadline_at,
    now,
):
    members = tuple(member_ids)

    if (
        len(members) != 2
        or len(set(members)) != 2
        or any(
            type(member) is not int
            or member <= 0
            for member in members
        )
    ):
        raise ValueError("Invalid battle participants")

    for timestamp in (started_at, deadline_at, now):
        validate_timestamp(timestamp)

    if deadline_at <= started_at:
        raise ValueError("Invalid battle timeline")

    # 경기 시작 전과 마감 후에는 기존 경기 정책을 따른다.
    if not started_at <= now < deadline_at:
        return None

    # 현재 경기 카운트다운 이후 발생한 이탈만 사용한다.
    earliest_ms = int(
        (
            started_at
            - timedelta(seconds=COUNTDOWN_SECONDS)
        ).timestamp() * 1000
    )

    now_ms = int(now.timestamp() * 1000)

    states = {
        member: classify_presence(
            presence.get(member),
            earliest_ms=earliest_ms,
            now_ms=now_ms,
        )
        for member in members
    }

    first, second = members

    if (
        states[first] == "expired"
        and states[second] == "expired"
    ):
        return DisconnectOutcome(
            finish_reason="VOID",
            winner_member_id=None,
        )

    for member, opponent in (
        (first, second),
        (second, first),
    ):
        if (
            states[member] == "expired"
            and states[opponent] == "connected"
        ):
            return DisconnectOutcome(
                finish_reason="DISCONNECT",
                winner_member_id=opponent,
                disconnected_member_id=member,
            )

    return None
