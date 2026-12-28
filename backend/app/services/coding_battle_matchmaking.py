import json
import logging
from uuid import UUID, uuid4

from redis.asyncio import Redis
from redis.exceptions import RedisError

logger = logging.getLogger(__name__)


DIFFICULTIES = ("easy", "normal", "hard")

QUEUE_TTL_SECONDS = 120
MAX_QUEUE_SIZE = 1000

DEFAULT_PREFIX = "playmate:battle:matchmaking"


MATCHMAKING_SCRIPT = '''
local states = KEYS[1]
local expires = KEYS[2]
local sequence = KEYS[3]
local reservations = KEYS[4]

local queues = {
    easy = KEYS[5],
    normal = KEYS[6],
    hard = KEYS[7]
}

local action = ARGV[1]
local member = ARGV[2]
local difficulty = ARGV[3]
local identifier = ARGV[4]
local ttl = tonumber(ARGV[5])
local max_queue_size = tonumber(ARGV[6])
local match_id = ARGV[7]

local time = redis.call("TIME")
local now = tonumber(time[1]) * 1000
    + math.floor(tonumber(time[2]) / 1000)

local function reply(value)
    return cjson.encode(value)
end

local function remove_waiting(id, state)
    redis.call("ZREM", queues[state.difficulty], id)
    redis.call("ZREM", expires, id)
    redis.call("HDEL", states, id)
end

local function read_state(id)
    local raw = redis.call("HGET", states, id)

    if not raw then
        return nil
    end

    local state = cjson.decode(raw)

    -- 예약 원본이 유실된 고아 상태는 제거한다.
    if state.state == "reserved"
        or state.state == "matched" then

        if not state.reservation_id
            or redis.call(
                "HEXISTS",
                reservations,
                state.reservation_id
            ) == 0 then

            redis.call("HDEL", states, id)
            return nil
        end
    end

    if state.state == "waiting"
        and state.expires_at <= now then
        remove_waiting(id, state)
        return nil
    end

    return state
end

-- 만료된 대기열 정리: 요청당 최대 128개
local expired = redis.call(
    "ZRANGEBYSCORE",
    expires,
    "-inf",
    now,
    "LIMIT",
    0,
    128
)

for _, id in ipairs(expired) do
    read_state(id)
    redis.call("ZREM", expires, id)
end

-- 사용자 상태 확인
if action == "status" then
    local current = read_state(member)

    if current then
        return reply(current)
    end

    return reply({state = "idle"})
end

-- 대기열 등록
if action == "join" then
    local current = read_state(member)

    if current then
        if current.difficulty ~= difficulty then
            return reply({
                state = "conflict",
                current = current
            })
        end

        -- 중복 신청은 기존 티켓 반환
        return reply(current)
    end

    local queue = queues[difficulty]

    if redis.call("ZCARD", queue) >= max_queue_size then
        return reply({state = "queue_full"})
    end

    local order = redis.call("INCR", sequence)

    local state = {
        state = "waiting",
        member_id = member,
        difficulty = difficulty,
        ticket_id = identifier,
        queued_at = now,
        expires_at = now + ttl * 1000
    }

    redis.call("HSET", states, member, reply(state))

    redis.call(
        "ZADD",
        queue,
        order,
        member
    )

    redis.call(
        "ZADD",
        expires,
        state.expires_at,
        member
    )

    return reply(state)
end

-- 매칭 취소
if action == "cancel" then
    local current = read_state(member)

    if not current then
        return reply({state = "idle"})
    end

    if current.ticket_id ~= identifier then
        return reply({state = "ticket_mismatch"})
    end

    -- 이미 예약된 사용자는 임의 삭제하지 않는다.
    if current.state ~= "waiting" then
        return reply(current)
    end

    remove_waiting(member, current)

    return reply({
        state = "cancelled",
        ticket_id = identifier
    })
end

-- 동일 난이도 사용자 2명 원자적 확보
if action == "reserve" then
    local existing = redis.call(
        "HGET",
        reservations,
        identifier
    )

    if existing then
        local reservation = cjson.decode(existing)

        if reservation.difficulty ~= difficulty then
            return reply({state = "conflict"})
        end

        return existing
    end

    local queue = queues[difficulty]
    local players = {}

    -- 가장 앞에 있는 유효한 사용자 2명을 선택한다.
    while true do
        local candidates = redis.call(
            "ZRANGE",
            queue,
            0,
            1
        )

        if #candidates < 2 then
            return reply({state = "empty"})
        end

        players = {}

        for _, id in ipairs(candidates) do
            local current = read_state(id)

            if current
                and current.state == "waiting"
                and current.difficulty == difficulty then
                table.insert(players, current)
            else
                redis.call("ZREM", queue, id)
            end
        end

        if #players == 2 then
            break
        end
    end

    local reservation = {
        state = "reserved",
        reservation_id = identifier,
        difficulty = difficulty,
        created_at = now,
        players = {}
    }

    for _, player in ipairs(players) do
        player.state = "reserved"
        player.reservation_id = identifier

        redis.call(
            "HSET",
            states,
            player.member_id,
            reply(player)
        )

        redis.call("ZREM", queue, player.member_id)
        redis.call("ZREM", expires, player.member_id)

        table.insert(reservation.players, {
            member_id = player.member_id,
            ticket_id = player.ticket_id
        })
    end

    redis.call(
        "HSET",
        reservations,
        identifier,
        reply(reservation)
    )

    return reply(reservation)
end

if action == "confirm" or action == "release" then
    local raw = redis.call(
        "HGET",
        reservations,
        identifier
    )

    if not raw then
        return reply({state = "not_found"})
    end

    local reservation = cjson.decode(raw)

    if reservation.state == "matched" then
        if action == "confirm"
            and reservation.match_id == match_id then
            return reply(reservation)
        end

        return reply({state = "conflict"})
    end

    if reservation.state == "released" then
        if action == "release" then
            return reply(reservation)
        end

        return reply({state = "conflict"})
    end

    if reservation.state ~= "reserved" then
        return reply({state = "conflict"})
    end

    local player_states = {}

    for _, player in ipairs(reservation.players) do
        local current = read_state(player.member_id)

        if not current
            or current.state ~= "reserved"
            or current.reservation_id ~= identifier then

            return reply({state = "conflict"})
        end

        table.insert(player_states, current)
    end

    if action == "confirm" then
        reservation.state = "matched"
        reservation.match_id = match_id

        for _, current in ipairs(player_states) do
            current.state = "matched"
            current.match_id = match_id

            redis.call(
                "HSET",
                states,
                current.member_id,
                reply(current)
            )
        end
    else
        reservation.state = "released"

        for _, current in ipairs(player_states) do
            redis.call(
                "HDEL",
                states,
                current.member_id
            )
        end
    end

    redis.call(
        "HSET",
        reservations,
        identifier,
        reply(reservation)
    )

    return reply(reservation)
end

-- DB 검증을 완료한 내부 복구 Worker 전용 작업.
if action == "retire_reservation" then
    local raw = redis.call(
        "HGET", reservations, identifier
    )

    if not raw then
        return reply({state = "not_found"})
    end

    local reservation = cjson.decode(raw)

    for _, player in ipairs(reservation.players) do
        local current = read_state(player.member_id)

        -- 새로운 매칭 상태는 삭제하지 않는다.
        if current
            and current.reservation_id == identifier
            and (
                current.state == "reserved"
                or current.state == "matched"
            ) then

            redis.call(
                "HDEL", states, player.member_id
            )
        end
    end

    redis.call("HDEL", reservations, identifier)

    return reply({
        state = "retired",
        players = reservation.players
    })
end

-- DB에서 종료된 경기임을 확인한 후 사용자 상태 정리
if action == "clear_match" then
    local current = read_state(member)

    if not current then
        return reply({state = "idle"})
    end

    if current.state ~= "matched"
        or current.match_id ~= match_id then
        return reply({state = "conflict"})
    end

    redis.call("HDEL", states, member)

    return reply({state = "idle"})
end

return reply({state = "invalid_action"})
'''


class CodingBattleMatchmaking:

    def __init__(
        self,
        client: Redis,
        *,
        prefix: str = DEFAULT_PREFIX,
        ttl_seconds: int = QUEUE_TTL_SECONDS,
    ):
        if not isinstance(prefix, str) or not prefix:
            raise ValueError("Invalid prefix")

        if type(ttl_seconds) is not int or not 1 <= ttl_seconds <= 3600:
            raise ValueError("Invalid queue TTL")

        self.client = client
        self.prefix = prefix
        self.ttl_seconds = ttl_seconds

        self.keys = [
            f"{prefix}:members",
            f"{prefix}:expires",
            f"{prefix}:sequence",
            f"{prefix}:reservations",
            *[
                f"{prefix}:queue:{difficulty}"
                for difficulty in DIFFICULTIES
            ],
        ]

        self._script = client.register_script(
            MATCHMAKING_SCRIPT
        )

    @staticmethod
    def _member_id(value: int) -> str:
        if type(value) is not int or not 1 <= value <= 2**63 - 1:
            raise ValueError("Invalid member ID")

        return str(value)

    @staticmethod
    def _difficulty(value: str) -> str:
        if value not in DIFFICULTIES:
            raise ValueError("Invalid difficulty")

        return value

    @staticmethod
    def _uuid(value: str) -> str:
        try:
            return str(UUID(str(value)))
        except (ValueError, TypeError, AttributeError) as exc:
            raise ValueError("Invalid identifier") from exc

    async def _execute(
        self,
        action: str,
        *,
        member: str = "",
        difficulty: str = "",
        identifier: str = "",
        match_id: str = "",
    ) -> dict:
        raw = await self._script(
            keys=self.keys,
            args=[
                action,
                member,
                difficulty,
                identifier,
                self.ttl_seconds,
                MAX_QUEUE_SIZE,
                match_id,
            ],
        )

        result = json.loads(raw)

        if not isinstance(result, dict) or "state" not in result:
            raise RuntimeError("Invalid matchmaking response")

        if action == "join" and result["state"] == "waiting":
            await self.notify_members([member])

        elif action == "cancel" and result["state"] == "cancelled":
            await self.notify_members([member])

        elif action in {"confirm", "release"}:
            if result["state"] in {"matched", "released"}:
                await self.notify_members([
                    player["member_id"]
                    for player in result.get("players", [])
                ])

        elif action == "clear_match" and result["state"] == "idle":
            await self.notify_members([member])

        return result

    async def join(
        self,
        member_id: int,
        difficulty: str,
    ) -> dict:
        return await self._execute(
            "join",
            member=self._member_id(member_id),
            difficulty=self._difficulty(difficulty),
            identifier=str(uuid4()),
        )

    async def status(self, member_id: int) -> dict:
        return await self._execute(
            "status",
            member=self._member_id(member_id),
        )

    async def cancel(
        self,
        member_id: int,
        ticket_id: str,
    ) -> dict:
        return await self._execute(
            "cancel",
            member=self._member_id(member_id),
            identifier=self._uuid(ticket_id),
        )

    async def reserve(
        self,
        difficulty: str,
        reservation_id: str,
    ) -> dict:
        return await self._execute(
            "reserve",
            difficulty=self._difficulty(difficulty),
            identifier=self._uuid(reservation_id),
        )

    async def confirm(
        self,
        reservation_id: str,
        match_id: int,
    ) -> dict:
        return await self._execute(
            "confirm",
            identifier=self._uuid(reservation_id),
            match_id=self._member_id(match_id),
        )

    async def release(
        self,
        reservation_id: str,
    ) -> dict:
        return await self._execute(
            "release",
            identifier=self._uuid(reservation_id),
        )

    async def get_reservation(
        self,
        reservation_id: str,
    ) -> dict | None:
        identifier = self._uuid(reservation_id)

        raw = await self.client.hget(
            self.keys[3],
            identifier,
        )

        if raw is None:
            return None

        result = json.loads(raw)

        if not isinstance(result, dict):
            raise RuntimeError("Invalid reservation")

        return result

    async def scan_reservations(
        self,
        cursor=0,
        count=20,
    ):
        # KEYS나 HGETALL 대신 점진적인 HSCAN을 사용한다.
        next_cursor, records = await self.client.hscan(
            self.keys[3],
            cursor=cursor,
            count=count,
        )

        return int(next_cursor), list(records)

    async def retire_reservation(
        self,
        reservation_id,
    ):
        return await self._execute(
            "retire_reservation",
            identifier=self._uuid(reservation_id),
        )

    async def clear_match(
        self,
        member_id: int,
        match_id: int,
    ) -> dict:
        return await self._execute(
            "clear_match",
            member=self._member_id(member_id),
            match_id=self._member_id(match_id),
        )

    def event_channel(self, member_id: int) -> str:
        identifier = self._member_id(member_id)
        return f"{self.prefix}:events:{identifier}"

    async def notify_members(self, member_ids):
        for member_id in set(member_ids):
            channel = self.event_channel(int(member_id))

            try:
                # 상태나 개인정보 대신 변경 신호만 전송한다.
                await self.client.publish(channel, "changed")

            except RedisError as exc:
                # 알림 실패가 이미 확정된 경기 결과를 변경하지 않는다.
                logger.warning(
                    "Battle notification failed: %s",
                    type(exc).__name__,
                )
