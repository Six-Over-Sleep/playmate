"""코딩 배틀 전용 회원별 REST API 요청 제한."""

import logging
import math

from fastapi import Depends, HTTPException, Request
from redis.exceptions import RedisError

from app.core.auth import get_current_member_id
from app.core.coding_battle_config import is_battle_member_allowed


logger = logging.getLogger(__name__)

WINDOW_MS = 60000

LIMITS = {
    "read": 180,
    "queue": 90,
    "submit": 30,
    "report": 30,
    "action": 30,
}

DEFAULT_PREFIX = "playmate:battle:rate-limit"


RATE_LIMIT_SCRIPT = """
local key = KEYS[1]
local limit = tonumber(ARGV[1])
local window = tonumber(ARGV[2])

local current = tonumber(
    redis.call("GET", key) or "0"
)

if current == 0 then
    redis.call("SET", key, 1, "PX", window)
    return {1, window}
end

local ttl = redis.call("PTTL", key)

if ttl < 0 then
    redis.call("PEXPIRE", key, window)
    ttl = window
end

-- 제한된 요청으로 만료 시간이 연장되지 않는다.
if current >= limit then
    return {0, ttl}
end

redis.call("INCR", key)

return {1, ttl}
"""


def request_group(method, route_path):
    if method in {"GET", "HEAD"}:
        return "read"

    if route_path.startswith(
        "/api/coding-battle/queue"
    ):
        return "queue"

    if route_path.endswith("/report"):
        return "report"

    if route_path.endswith("/submissions"):
        return "submit"

    return "action"


class BattleRateLimiter:
    def __init__(
        self,
        client,
        *,
        prefix=DEFAULT_PREFIX,
    ):
        self.client = client
        self.prefix = prefix

    def key(self, member_id, group):
        if (
            type(member_id) is not int
            or not 1 <= member_id <= 2**63 - 1
        ):
            raise ValueError("Invalid member ID")

        if group not in LIMITS:
            raise ValueError("Invalid rate limit group")

        return f"{self.prefix}:{member_id}:{group}"

    async def consume(self, member_id, group):
        allowed, remaining_ms = await self.client.eval(
            RATE_LIMIT_SCRIPT,
            1,
            self.key(member_id, group),
            LIMITS[group],
            WINDOW_MS,
        )

        return (
            allowed == 1,
            max(1, math.ceil(remaining_ms / 1000)),
        )


async def enforce_battle_rate_limit(
    request: Request,
    member_id: int = Depends(get_current_member_id),
):
    if not is_battle_member_allowed(member_id):
        raise HTTPException(
            status_code=403,
            detail="BATTLE_BETA_ACCESS_DENIED",
            headers={"Cache-Control": "no-store"},
        )

    client = getattr(
        request.app.state,
        "battle_redis",
        None,
    )

    if client is None:
        raise HTTPException(
            status_code=503,
            detail="BATTLE_UNAVAILABLE",
            headers={"Cache-Control": "no-store"},
        )

    # URL의 경기 ID를 제한 키에 넣지 않는다.
    # 다른 경기 ID로 요청해도 제한을 우회할 수 없다.
    route = request.scope.get("route")

    group = request_group(
        request.method,
        getattr(route, "path", request.url.path),
    )

    try:
        allowed, retry_after = await BattleRateLimiter(
            client
        ).consume(member_id, group)

    except (RedisError, RuntimeError, ValueError) as exc:
        logger.warning(
            "Battle rate limit unavailable: %s",
            type(exc).__name__,
        )

        raise HTTPException(
            status_code=503,
            detail="BATTLE_TEMPORARILY_UNAVAILABLE",
            headers={"Cache-Control": "no-store"},
        ) from exc

    if not allowed:
        raise HTTPException(
            status_code=429,
            detail="BATTLE_RATE_LIMITED",
            headers={
                "Retry-After": str(retry_after),
                "Cache-Control": "no-store",
            },
        )
