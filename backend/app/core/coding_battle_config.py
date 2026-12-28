"""코딩 배틀 환경별 활성화 및 운영 베타 접근 정책."""

import os
import re

DEVELOPMENT_ENVIRONMENTS = frozenset({"development", "test"})


def parse_beta_members(value: str | None) -> frozenset[int]:
    if not value:
        return frozenset()

    parts = [item.strip() for item in value.split(",")]

    if not 2 <= len(parts) <= 12:
        return frozenset()

    if any(not re.fullmatch(r"[1-9][0-9]{0,18}", item) for item in parts):
        return frozenset()

    members = frozenset(map(int, parts))

    if len(members) != len(parts) or any(
        member > 2**63 - 1 for member in members
    ):
        return frozenset()

    return members


def is_battle_enabled(
    app_env: str,
    enabled: str | None,
    beta_members: str | None = None,
) -> bool:
    if enabled != "1":
        return False

    if app_env in DEVELOPMENT_ENVIRONMENTS:
        return True

    return app_env == "production" and bool(
        parse_beta_members(beta_members)
    )


def is_battle_member_allowed(member_id: int) -> bool:
    app_env = os.getenv("APP_ENV", "production").lower()

    if app_env in DEVELOPMENT_ENVIRONMENTS:
        return True

    members = os.getenv("PLAYMATE_BATTLE_BETA_MEMBERS")

    return (
        is_battle_enabled(
            app_env,
            os.getenv("PLAYMATE_BATTLE_ENABLED"),
            members,
        )
        and member_id in parse_beta_members(members)
    )
