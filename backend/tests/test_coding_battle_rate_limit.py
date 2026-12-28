import asyncio
import os

from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest

from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from redis.exceptions import RedisError

from app.core.coding_battle_redis import open_battle_redis
from app.services import coding_battle_rate_limit as rate


@pytest.mark.parametrize(
    "method,path,expected",
    [
        ("GET", "/api/coding-battle/queue", "read"),
        ("GET", "/api/coding-battle/matches/500", "read"),
        ("POST", "/api/coding-battle/queue", "queue"),
        ("POST", "/api/coding-battle/queue/reconcile", "queue"),
        ("DELETE", "/api/coding-battle/queue/abc", "queue"),
        ("POST", "/api/coding-battle/matches/500/submissions", "submit"),
        ("POST", "/api/coding-battle/matches/500/submissions/1/report", "report"),
        ("POST", "/api/coding-battle/matches/500/forfeit", "action"),
    ],
)
def test_request_group(method, path, expected):
    assert rate.request_group(method, path) == expected


def run_scenario(scenario):
    if os.getenv("PLAYMATE_BATTLE_REDIS_TEST") != "1":
        pytest.skip("Local Redis integration disabled")

    async def run():
        async with open_battle_redis(
            "redis://127.0.0.1:56379/0"
        ) as client:
            limiter = rate.BattleRateLimiter(
                client,
                prefix="playmate:battle:rate:test:" + uuid4().hex,
            )

            try:
                await scenario(limiter)
            finally:
                await client.delete(*[
                    limiter.key(member, group)
                    for member in (1, 2)
                    for group in rate.LIMITS
                ])

    asyncio.run(run())


def test_concurrent_request_limit(monkeypatch):
    monkeypatch.setitem(rate.LIMITS, "submit", 3)

    async def scenario(limiter):
        results = await asyncio.gather(*[
            limiter.consume(1, "submit")
            for _ in range(20)
        ])

        assert sum(
            allowed for allowed, _ in results
        ) == 3

    run_scenario(scenario)


def test_members_are_isolated(monkeypatch):
    monkeypatch.setitem(rate.LIMITS, "submit", 1)

    async def scenario(limiter):
        assert (await limiter.consume(1, "submit"))[0]
        assert not (await limiter.consume(1, "submit"))[0]
        assert (await limiter.consume(2, "submit"))[0]

    run_scenario(scenario)


def test_request_groups_are_isolated(monkeypatch):
    monkeypatch.setitem(rate.LIMITS, "submit", 1)

    async def scenario(limiter):
        assert (await limiter.consume(1, "submit"))[0]
        assert not (await limiter.consume(1, "submit"))[0]
        assert (await limiter.consume(1, "report"))[0]
        assert (await limiter.consume(1, "read"))[0]

    run_scenario(scenario)


def test_rejection_does_not_extend_ttl(monkeypatch):
    monkeypatch.setitem(rate.LIMITS, "submit", 1)

    async def scenario(limiter):
        await limiter.consume(1, "submit")

        key = limiter.key(1, "submit")

        await limiter.client.pexpire(key, 10000)

        allowed, retry_after = await limiter.consume(
            1, "submit"
        )

        assert not allowed
        assert 1 <= retry_after <= 10

        assert (
            await limiter.client.pttl(key)
        ) <= 10000

    run_scenario(scenario)


def test_expired_window_is_reset(monkeypatch):
    monkeypatch.setitem(rate.LIMITS, "submit", 1)

    async def scenario(limiter):
        assert (await limiter.consume(1, "submit"))[0]

        await limiter.client.pexpire(
            limiter.key(1, "submit"), 1
        )

        await asyncio.sleep(0.05)

        assert (await limiter.consume(1, "submit"))[0]

    run_scenario(scenario)


def test_invalid_identifiers():
    limiter = rate.BattleRateLimiter(None)

    for value in (0, -1, True, "1"):
        with pytest.raises(ValueError):
            limiter.key(value, "read")


@pytest.fixture
def environment(monkeypatch):
    app = FastAPI()

    app.state.battle_redis = Mock()

    app.dependency_overrides[
        rate.get_current_member_id
    ] = lambda: 1

    limiter = Mock()
    limiter.consume = AsyncMock(
        return_value=(True, 60)
    )

    monkeypatch.setattr(
        rate,
        "BattleRateLimiter",
        Mock(return_value=limiter),
    )

    @app.get(
        "/api/coding-battle/queue",
        dependencies=[
            Depends(rate.enforce_battle_rate_limit)
        ],
    )
    async def queue_status():
        return {"state": "idle"}

    with TestClient(app) as client:
        yield client, limiter


def test_allowed_request(environment):
    client, limiter = environment

    response = client.get(
        "/api/coding-battle/queue"
    )

    assert response.status_code == 200

    limiter.consume.assert_awaited_once_with(
        1, "read"
    )


def test_rate_limit_returns_retry_after(environment):
    client, limiter = environment

    limiter.consume.return_value = (False, 17)

    response = client.get(
        "/api/coding-battle/queue"
    )

    assert response.status_code == 429
    assert response.headers["Retry-After"] == "17"

    assert response.json()["detail"] == (
        "BATTLE_RATE_LIMITED"
    )


def test_redis_failure_returns_503(environment):
    client, limiter = environment

    limiter.consume.side_effect = RedisError(
        "PRIVATE CONNECTION INFORMATION"
    )

    response = client.get(
        "/api/coding-battle/queue"
    )

    assert response.status_code == 503
    assert "PRIVATE" not in response.text


def test_production_beta_rest_access_denied(environment, monkeypatch):
    client, limiter = environment

    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("PLAYMATE_BATTLE_ENABLED", "1")
    monkeypatch.setenv("PLAYMATE_BATTLE_BETA_MEMBERS", "10,20")

    response = client.get("/api/coding-battle/queue")

    assert response.status_code == 403
    assert response.json()["detail"] == "BATTLE_BETA_ACCESS_DENIED"
    limiter.consume.assert_not_awaited()


def test_production_beta_rest_access_allowed(environment, monkeypatch):
    client, limiter = environment

    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("PLAYMATE_BATTLE_ENABLED", "1")
    monkeypatch.setenv("PLAYMATE_BATTLE_BETA_MEMBERS", "1,2")

    response = client.get("/api/coding-battle/queue")

    assert response.status_code == 200
