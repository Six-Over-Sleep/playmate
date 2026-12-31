import asyncio
import threading
from anyio import from_thread

from uuid import uuid4

from unittest.mock import AsyncMock, MagicMock, Mock

import pytest

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from starlette.websockets import WebSocketDisconnect

from app.routers import coding_battle_ws as ws_api


ORIGIN = {
    "Origin": "http://localhost:5173",
}

WS_PATH = "/api/ws/coding-battle"


@pytest.fixture
def environment(monkeypatch):
    monkeypatch.setenv(
        "FRONTEND_ORIGINS",
        "http://localhost:5173",
    )

    application = FastAPI()
    application.include_router(ws_api.router)

    signal = threading.Event()

    pubsub = MagicMock()
    pubsub.subscribe = AsyncMock()

    async def get_message(**kwargs):
        await asyncio.sleep(0.01)

        if signal.is_set():
            signal.clear()
            return {
                "type": "message",
                "data": "changed",
            }

        return None

    pubsub.get_message = AsyncMock(
        side_effect=get_message
    )

    redis = MagicMock()
    redis.pubsub.return_value.__aenter__.return_value = pubsub

    owners = {}

    async def connect(member_id):
        token = str(uuid4())
        owners[member_id] = token
        return token

    async def ownership(member_id, token):
        current = owners.get(member_id)

        if current is None:
            return "lost"

        return (
            "owned"
            if current == token
            else "superseded"
        )

    async def heartbeat(member_id, token):
        return owners.get(member_id) == token

    async def disconnect(
        member_id, token, *, confirmed=False
    ):
        if owners.get(member_id) != token:
            return False

        owners.pop(member_id)
        return True

    presence = Mock()
    presence.connect = AsyncMock(side_effect=connect)
    presence.ownership = AsyncMock(side_effect=ownership)
    presence.heartbeat = AsyncMock(side_effect=heartbeat)
    presence.disconnect = AsyncMock(side_effect=disconnect)

    monkeypatch.setattr(
        ws_api,
        "BattlePresence",
        Mock(return_value=presence),
    )

    monkeypatch.setattr(
        ws_api,
        "register_connection",
        lambda instance, member_id: from_thread.run(
            instance.connect,
            member_id,
        ),
    )

    application.state.battle_redis = redis
    application.state.battle_ws_slots = asyncio.Semaphore(12)

    auth = Mock(return_value=1)

    monkeypatch.setattr(
        ws_api,
        "get_current_member_id",
        auth,
    )

    state = AsyncMock(
        return_value={"state": "idle"}
    )

    monkeypatch.setattr(
        ws_api,
        "get_queue_state",
        state,
    )

    monkeypatch.setattr(
        ws_api,
        "read_lobby",
        Mock(return_value={
            "match_id": "500",
            "state": "waiting",
            "problem": None,
        }),
    )

    with TestClient(application) as client:
        yield client, application, auth, state, pubsub, signal


def test_initial_snapshot(environment):
    client, _, _, _, pubsub, _ = environment

    with client.websocket_connect(
        WS_PATH,
        headers=ORIGIN,
    ) as ws:
        message = ws.receive_json()

        assert message["type"] == "queue.snapshot"
        assert message["payload"] == {"state": "idle"}
        assert "event_id" in message
        assert "server_now" in message

    pubsub.subscribe.assert_awaited_once_with(
        "playmate:battle:matchmaking:events:1"
    )


def test_invalid_origin(environment):
    client, *_ = environment

    with pytest.raises(WebSocketDisconnect) as error:
        with client.websocket_connect(
            WS_PATH,
            headers={"Origin": "https://invalid.example"},
        ):
            pass

    assert error.value.code == 1008


def test_missing_origin(environment):
    client, *_ = environment

    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect(WS_PATH):
            pass


def test_unauthenticated(environment):
    client, _, auth, *_ = environment

    auth.side_effect = HTTPException(401)

    with pytest.raises(WebSocketDisconnect) as error:
        with client.websocket_connect(
            WS_PATH,
            headers=ORIGIN,
        ):
            pass

    assert error.value.code == 1008


def test_disabled_websocket(environment):
    client, application, *_ = environment

    application.state.battle_redis = None

    with pytest.raises(WebSocketDisconnect) as error:
        with client.websocket_connect(
            WS_PATH,
            headers=ORIGIN,
        ):
            pass

    assert error.value.code == 1013


def test_ping_pong(environment):
    client, *_ = environment

    with client.websocket_connect(
        WS_PATH,
        headers=ORIGIN,
    ) as ws:
        ws.receive_json()

        ws.send_json({"type": "ping"})

        assert ws.receive_json()["type"] == "pong"


def test_resume_uses_authenticated_member(environment):
    client, _, _, state, _, _ = environment

    with client.websocket_connect(
        WS_PATH,
        headers=ORIGIN,
    ) as ws:
        ws.receive_json()

        ws.send_json({
            "type": "session.resume",
            "match_id": "999",
            "state_version": 99,
        })

        assert ws.receive_json()["payload"] == {
            "state": "idle"
        }

    for call in state.await_args_list:
        assert call.args[1] == 1


@pytest.mark.parametrize(
    "payload",
    [
        {"type": "subscribe", "member_id": 2},
        {"type": "ping", "member_id": 2},
        {"type": "unknown"},
        [],
    ],
)
def test_invalid_message(environment, payload):
    client, *_ = environment

    with client.websocket_connect(
        WS_PATH,
        headers=ORIGIN,
    ) as ws:
        ws.receive_json()
        ws.send_json(payload)

        message = ws.receive_json()

        assert message["type"] == "error"
        assert message["payload"]["code"] == "INVALID_MESSAGE"


def test_pubsub_match_found(environment):
    client, _, _, state, _, signal = environment

    with client.websocket_connect(
        WS_PATH,
        headers=ORIGIN,
    ) as ws:
        ws.receive_json()

        state.return_value = {
            "state": "matched",
            "match_id": "500",
            "difficulty": "easy",
        }

        signal.set()

        event = ws.receive_json()

        assert event["type"] == "match.found"
        assert event["match_id"] == "500"
        assert event["payload"]["state"] == "matched"


def test_oversized_message_rejected(environment):
    client, *_ = environment

    with client.websocket_connect(
        WS_PATH,
        headers=ORIGIN,
    ) as ws:
        ws.receive_json()

        ws.send_text("x" * 2049)

        assert ws.receive_json()["type"] == "error"


def test_lobby_snapshot_transitions(monkeypatch):
    async def scenario():
        websocket = Mock()
        service = Mock()

        monkeypatch.setattr(
            ws_api,
            "get_queue_state",
            AsyncMock(return_value={
                "state": "matched",
                "match_id": "500",
                "difficulty": "easy",
            }),
        )

        base = {
            "match_id": "500",
            "problem": None,
            "players": [
                {"member_id": "1", "ready": False},
                {"member_id": "2", "ready": False},
            ],
        }

        waiting = {
            **base,
            "state": "waiting",
            "server_now": "time1",
        }

        countdown = {
            **base,
            "state": "countdown",
            "server_now": "time2",
            "players": [
                {"member_id": "1", "ready": True},
                {"member_id": "2", "ready": True},
            ],
        }

        playing = {
            **countdown,
            "state": "playing",
            "problem": {"title": "Public problem"},
        }

        monkeypatch.setattr(
            ws_api,
            "read_lobby",
            Mock(side_effect=[
                waiting,
                countdown,
                playing,
                {**playing, "server_now": "time4"},
            ]),
        )

        emit = AsyncMock()

        monkeypatch.setattr(
            ws_api,
            "send_event",
            emit,
        )

        previous = None

        for _ in range(4):
            previous = await ws_api.send_snapshot(
                websocket,
                service,
                1,
                previous,
            )

        event_types = [
            call.args[1]
            for call in emit.await_args_list
        ]

        assert event_types == [
            "match.found",
            "match.snapshot",
            "battle.countdown",
            "battle.started",
        ]

        assert emit.await_args_list[2].args[2]["problem"] is None

        assert emit.await_args_list[3].args[2]["problem"] == {
            "title": "Public problem"
        }

    asyncio.run(scenario())


def test_lobby_cancelled_snapshot(monkeypatch):
    async def scenario():
        monkeypatch.setattr(
            ws_api,
            "get_queue_state",
            AsyncMock(return_value={"state": "idle"}),
        )

        monkeypatch.setattr(
            ws_api,
            "read_lobby",
            Mock(return_value={
                "match_id": "500",
                "state": "cancelled",
                "problem": None,
            }),
        )

        emit = AsyncMock()

        monkeypatch.setattr(
            ws_api,
            "send_event",
            emit,
        )

        await ws_api.send_snapshot(
            Mock(),
            Mock(),
            1,
            {
                "queue": {
                    "state": "matched",
                    "match_id": "500",
                },
                "lobby": {
                    "state": "waiting",
                },
            },
        )

        assert any(
            call.args[2].get("state") == "cancelled"
            for call in emit.await_args_list
        )

    asyncio.run(scenario())


def test_countdown_auto_refresh(environment, monkeypatch):
    client, _, _, state, _, _ = environment

    state.return_value = {
        "state": "matched",
        "match_id": "500",
        "difficulty": "easy",
    }

    read = Mock(return_value={
        "match_id": "500",
        "state": "countdown",
        "problem": None,
    })

    monkeypatch.setattr(
        ws_api,
        "read_lobby",
        read,
    )

    monkeypatch.setattr(
        ws_api,
        "COUNTDOWN_REFRESH_SECONDS",
        0.02,
    )

    with client.websocket_connect(
        WS_PATH,
        headers=ORIGIN,
    ) as ws:

        assert ws.receive_json()["type"] == "match.found"

        countdown = ws.receive_json()

        assert countdown["type"] == "battle.countdown"
        assert countdown["payload"]["problem"] is None

        # 새로운 Pub/Sub 메시지 없이도 경기 시작을 감지한다.
        read.return_value = {
            "match_id": "500",
            "state": "playing",
            "problem": {"title": "Public problem"},
        }

        started = ws.receive_json()

        assert started["type"] == "battle.started"
        assert started["payload"]["problem"] is not None

def test_submission_progress_snapshot(monkeypatch):
    async def scenario():
        monkeypatch.setattr(
            ws_api,
            "get_queue_state",
            AsyncMock(return_value={
                "state": "matched",
                "match_id": "500",
                "difficulty": "easy",
            }),
        )

        base = {
            "match_id": "500",
            "state": "playing",
            "problem": {"title": "Public problem"},
            "server_now": "time1",
            "players": [
                {
                    "member_id": "1",
                    "remaining_attempts": 3,
                    "submission_pending": False,
                },
                {
                    "member_id": "2",
                    "remaining_attempts": 3,
                    "submission_pending": False,
                },
            ],
        }

        changed = {
            **base,
            "server_now": "time2",
            "players": [
                base["players"][0],
                {
                    **base["players"][1],
                    "remaining_attempts": 2,
                    "submission_pending": True,
                    "submission_status": "QUEUED",
                },
            ],
        }

        monkeypatch.setattr(
            ws_api,
            "read_lobby",
            Mock(side_effect=[
                base,
                changed,
                {**changed, "server_now": "time3"},
            ]),
        )

        emit = AsyncMock()

        monkeypatch.setattr(
            ws_api,
            "send_event",
            emit,
        )

        previous = None

        for _ in range(3):
            previous = await ws_api.send_snapshot(
                Mock(),
                Mock(),
                1,
                previous,
            )

        assert emit.await_count == 3

        last = emit.await_args_list[-1].args

        assert last[1] == "match.snapshot"

        opponent = last[2]["players"][1]

        assert opponent["remaining_attempts"] == 2
        assert opponent["submission_pending"] is True
        assert "pending_submission_id" not in opponent

    asyncio.run(scenario())

@pytest.mark.parametrize(
    "state,event_type",
    [
        ("finished", "battle.finished"),
        ("cancelled", "battle.cancelled"),
    ],
)
def test_terminal_match_event(
    monkeypatch,
    state,
    event_type,
):
    async def scenario():
        monkeypatch.setattr(
            ws_api,
            "get_queue_state",
            AsyncMock(return_value={"state": "idle"}),
        )

        terminal = {
            "match_id": "500",
            "state": state,
            "problem": None,
            "winner_member_id": (
                "1" if state == "finished" else None
            ),
            "finish_reason": (
                "ACCEPTED"
                if state == "finished"
                else "CANCELLED"
            ),
        }

        monkeypatch.setattr(
            ws_api,
            "read_lobby",
            Mock(return_value=terminal),
        )

        emit = AsyncMock()

        monkeypatch.setattr(
            ws_api,
            "send_event",
            emit,
        )

        previous = {
            "queue": {
                "state": "matched",
                "match_id": "500",
            },
            "lobby": {
                "state": "playing",
            },
        }

        next_state = await ws_api.send_snapshot(
            Mock(),
            Mock(),
            1,
            previous,
        )

        events = [
            call.args[1]
            for call in emit.await_args_list
        ]

        assert events == [
            "queue.snapshot",
            event_type,
        ]

        assert emit.await_args_list[-1].args[2] == terminal

        # 종료 상태가 바뀌지 않으면 중복 전송하지 않는다.
        emit.reset_mock()

        await ws_api.send_snapshot(
            Mock(),
            Mock(),
            1,
            next_state,
        )

        emit.assert_not_awaited()

    asyncio.run(scenario())


def test_connection_presence_heartbeat(environment):
    client, *_ = environment

    presence = ws_api.BattlePresence.return_value

    with client.websocket_connect(
        WS_PATH,
        headers=ORIGIN,
    ) as ws:
        ws.receive_json()

        ws.send_json({"type": "ping"})

        assert ws.receive_json()["type"] == "pong"

        presence.connect.assert_awaited_once_with(1)

        assert presence.heartbeat.await_count == 1


def test_invalid_message_does_not_renew_presence(environment):
    client, *_ = environment

    presence = ws_api.BattlePresence.return_value

    with client.websocket_connect(
        WS_PATH,
        headers=ORIGIN,
    ) as ws:
        ws.receive_json()

        ws.send_json({"type": "invalid"})

        assert ws.receive_json()["type"] == "error"

        presence.heartbeat.assert_not_awaited()


def test_new_connection_replaces_old(environment):
    client, *_ = environment

    with client.websocket_connect(
        WS_PATH,
        headers=ORIGIN,
    ) as old:

        old.receive_json()

        with client.websocket_connect(
            WS_PATH,
            headers=ORIGIN,
        ) as current:

            current.receive_json()

            old.send_json({"type": "ping"})

            with pytest.raises(WebSocketDisconnect) as error:
                old.receive_json()

            assert error.value.code == 4001

            current.send_json({"type": "ping"})

            assert current.receive_json()["type"] == "pong"


def test_lost_presence_closes_for_retry(environment):
    client, *_ = environment

    presence = ws_api.BattlePresence.return_value

    with client.websocket_connect(
        WS_PATH,
        headers=ORIGIN,
    ) as ws:

        ws.receive_json()

        presence.heartbeat.side_effect = None
        presence.heartbeat.return_value = False

        presence.ownership.side_effect = None
        presence.ownership.return_value = "lost"

        ws.send_json({"type": "ping"})

        with pytest.raises(WebSocketDisconnect) as error:
            ws.receive_json()

        assert error.value.code == 1013


def test_connected_session_expiration(
    environment,
    monkeypatch,
):
    client, _, auth, *_ = environment

    monkeypatch.setattr(
        ws_api, "AUTH_RECHECK_SECONDS", 0
    )

    auth.side_effect = [
        1,
        HTTPException(status_code=401),
    ]

    with client.websocket_connect(
        WS_PATH,
        headers=ORIGIN,
    ) as ws:
        ws.receive_json()

        with pytest.raises(WebSocketDisconnect) as error:
            ws.receive_json()

        assert error.value.code == 4003



@pytest.mark.parametrize(
    "close_code,expected",
    [
        (1000, True),
        (1001, True),
        (1006, False),
        (1012, False),
    ],
)
def test_disconnect_confirmation(
    environment,
    close_code,
    expected,
):
    client, *_ = environment

    presence = ws_api.BattlePresence.return_value

    import threading

    disconnected = threading.Event()

    original_disconnect = presence.disconnect.side_effect

    async def tracked_disconnect(*args, **kwargs):
        try:
            return await original_disconnect(
                *args, **kwargs
            )
        finally:
            disconnected.set()

    presence.disconnect.side_effect = tracked_disconnect

    with client.websocket_connect(
        WS_PATH,
        headers=ORIGIN,
    ) as ws:
        ws.receive_json()
        ws.close(code=close_code)

        # 서버가 종료 메시지를 처리할 때까지
        # 테스트 세션을 유지한다.
        assert disconnected.wait(timeout=5), (
            "Server disconnect cleanup timed out"
        )

    presence.disconnect.assert_awaited_once()

    assert (
        presence.disconnect.await_args.kwargs["confirmed"]
        is expected
    )


@pytest.mark.parametrize(
    "failed_event",
    ["queue.snapshot", "pong"],
)
def test_disconnect_during_send_releases_slot(
    environment,
    monkeypatch,
    failed_event,
):
    import threading

    client, application, *_ = environment
    presence = ws_api.BattlePresence.return_value

    cleaned = threading.Event()

    original_send = ws_api.send_event
    original_disconnect = presence.disconnect.side_effect

    async def interrupted_send(
        websocket,
        event_type,
        *args,
        **kwargs,
    ):
        if event_type == failed_event:
            raise WebSocketDisconnect(code=1006)

        return await original_send(
            websocket,
            event_type,
            *args,
            **kwargs,
        )

    async def tracked_disconnect(*args, **kwargs):
        try:
            return await original_disconnect(
                *args, **kwargs
            )
        finally:
            cleaned.set()

    monkeypatch.setattr(
        ws_api,
        "send_event",
        interrupted_send,
    )

    presence.disconnect.side_effect = tracked_disconnect

    with client.websocket_connect(
        WS_PATH,
        headers=ORIGIN,
    ) as ws:
        if failed_event == "pong":
            ws.receive_json()
            ws.send_json({"type": "ping"})

        assert cleaned.wait(timeout=5)

    presence.disconnect.assert_awaited_once()

    assert (
        presence.disconnect.await_args.kwargs["confirmed"]
        is False
    )

    assert application.state.battle_ws_slots._value == 12


def test_production_beta_websocket_denied(environment, monkeypatch):
    client, *_ = environment

    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("PLAYMATE_BATTLE_ENABLED", "1")
    monkeypatch.setenv("PLAYMATE_BATTLE_BETA_MEMBERS", "10,20")

    with pytest.raises(WebSocketDisconnect) as error:
        with client.websocket_connect(WS_PATH, headers=ORIGIN):
            pass

    assert error.value.code == 1008


def test_production_beta_websocket_allowed(environment, monkeypatch):
    client, *_ = environment

    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("PLAYMATE_BATTLE_ENABLED", "1")
    monkeypatch.setenv("PLAYMATE_BATTLE_BETA_MEMBERS", "1,2")

    with client.websocket_connect(WS_PATH, headers=ORIGIN) as ws:
        assert ws.receive_json()["type"] == "queue.snapshot"
