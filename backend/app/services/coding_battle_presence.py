"""Redis 기반 코딩 배틀 접속 상태 및 연결 소유권 관리."""

import json

from uuid import UUID, uuid4


HEARTBEAT_SECONDS = 15
LEASE_SECONDS = 45
RECONNECT_GRACE_SECONDS = 60
RETENTION_SECONDS = 3600

DEFAULT_PREFIX = "playmate:battle:presence"

SUPERSEDED_CLOSE_CODE = 4001


PRESENCE_SCRIPT = """
local action = ARGV[1]
local token = ARGV[2]
local lease_ms = tonumber(ARGV[3])
local grace_ms = tonumber(ARGV[4])
local retention_ms = tonumber(ARGV[5])
local confirmed = ARGV[6] == "1"

local server_time = redis.call("TIME")
local now = tonumber(server_time[1]) * 1000
    + math.floor(tonumber(server_time[2]) / 1000)

local key = KEYS[1]

if action == "connect" then

    redis.call(
        "HSET",
        key,
        "connection_id", token,
        "lease_until", now + lease_ms
    )

    redis.call("HDEL", key, "confirmed_disconnect")
    redis.call("PEXPIRE", key, retention_ms)

    return 1
end

if action == "ownership" then

    local owner = redis.call(
        "HGET", key, "connection_id"
    )

    local deadline = tonumber(
        redis.call("HGET", key, "lease_until")
        or "0"
    )

    if not owner or deadline <= now then
        return "lost"
    end

    if owner ~= token then
        return "superseded"
    end

    return "owned"
end

if action == "heartbeat" then

    local owner = redis.call(
        "HGET", key, "connection_id"
    )

    local deadline = tonumber(
        redis.call("HGET", key, "lease_until")
        or "0"
    )

    -- 이전 연결 또는 만료된 연결은 갱신할 수 없다.
    if owner ~= token or deadline <= now then
        return 0
    end

    redis.call(
        "HSET", key,
        "lease_until", now + lease_ms
    )

    redis.call("PEXPIRE", key, retention_ms)

    return 1
end

if action == "disconnect" then

    local owner = redis.call(
        "HGET", key, "connection_id"
    )

    if owner ~= token then
        return 0
    end

    local deadline = tonumber(
        redis.call("HGET", key, "lease_until")
        or tostring(now)
    )

    -- 이미 만료된 연결의 유예기간을 연장하지 않는다.
    redis.call(
        "HSET", key,
        "lease_until", math.min(now, deadline),
        "confirmed_disconnect",
        confirmed and deadline > now and "1" or "0"
    )

    redis.call("HDEL", key, "connection_id")
    redis.call("PEXPIRE", key, retention_ms)

    return 1
end

if action == "snapshot" then

    local results = {}

    for i, presence_key in ipairs(KEYS) do

        local deadline = tonumber(
            redis.call(
                "HGET",
                presence_key,
                "lease_until"
            ) or "0"
        )

        local owner = redis.call(
            "HGET",
            presence_key,
            "connection_id"
        )

        if deadline == 0 then

            results[i] = {
                state = "unknown"
            }

        elseif owner and deadline > now then

            results[i] = {
                state = "connected"
            }

        else

            local grace_until = deadline + grace_ms

            local state = "reconnecting"

            if now >= grace_until then
                state = "expired"
            end

            results[i] = {
                state = state,
                confirmed_disconnect = (
                    redis.call(
                        "HGET",
                        presence_key,
                        "confirmed_disconnect"
                    ) == "1"
                ),
                disconnected_at_ms = deadline,
                grace_until_ms = grace_until,
                remaining_ms = math.max(
                    0, grace_until - now
                )
            }
        end
    end

    return cjson.encode(results)
end

return redis.error_reply("INVALID_PRESENCE_ACTION")
"""


class BattlePresence:
    def __init__(
        self,
        client,
        *,
        prefix=DEFAULT_PREFIX,
    ):
        if not isinstance(prefix, str) or not prefix:
            raise ValueError("Invalid presence prefix")

        self.client = client
        self.prefix = prefix

    def key(self, member_id):
        if (
            type(member_id) is not int
            or not 1 <= member_id <= 2**63 - 1
        ):
            raise ValueError("Invalid member ID")

        return f"{self.prefix}:{member_id}"

    @staticmethod
    def validate_connection_id(connection_id):
        try:
            identifier = str(UUID(str(connection_id)))
        except (TypeError, ValueError, AttributeError) as exc:
            raise ValueError(
                "Invalid connection ID"
            ) from exc

        return identifier

    async def _execute(
        self,
        action,
        keys,
        connection_id="",
        *,
        confirmed=False,
    ):
        return await self.client.eval(
            PRESENCE_SCRIPT,
            len(keys),
            *keys,
            action,
            connection_id,
            LEASE_SECONDS * 1000,
            RECONNECT_GRACE_SECONDS * 1000,
            RETENTION_SECONDS * 1000,
            "1" if confirmed else "0",
        )

    async def connect(self, member_id):
        key = self.key(member_id)

        connection_id = str(uuid4())

        await self._execute(
            "connect",
            [key],
            connection_id,
        )

        return connection_id

    async def ownership(
        self,
        member_id,
        connection_id,
    ):
        # 소유권 조회는 Heartbeat 유효시간을 연장하지 않는다.
        result = await self._execute(
            "ownership",
            [self.key(member_id)],
            self.validate_connection_id(
                connection_id
            ),
        )

        if result not in {
            "owned",
            "superseded",
            "lost",
        }:
            raise RuntimeError("Invalid ownership state")

        return result

    async def heartbeat(
        self,
        member_id,
        connection_id,
    ):
        result = await self._execute(
            "heartbeat",
            [self.key(member_id)],
            self.validate_connection_id(
                connection_id
            ),
        )

        return result == 1

    async def disconnect(
        self,
        member_id,
        connection_id,
        *,
        confirmed=False,
    ):
        result = await self._execute(
            "disconnect",
            [self.key(member_id)],
            self.validate_connection_id(
                connection_id
            ),
            confirmed=confirmed is True,
        )

        return result == 1

    async def snapshot(self, member_ids):
        members = tuple(member_ids)

        if not 1 <= len(members) <= 2:
            raise ValueError(
                "Presence snapshot requires 1 or 2 members"
            )

        keys = [
            self.key(member_id)
            for member_id in members
        ]

        if len(set(keys)) != len(keys):
            raise ValueError("Duplicate member ID")

        # 두 참가자의 상태를 동일 Redis 시각으로 조회한다.
        raw = await self._execute(
            "snapshot",
            keys,
        )

        values = json.loads(raw)

        return dict(zip(members, values))

    async def status(self, member_id):
        result = await self.snapshot([member_id])

        return result[member_id]
