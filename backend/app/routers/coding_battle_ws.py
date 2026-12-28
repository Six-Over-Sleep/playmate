"""코딩 배틀 실시간 매칭 상태 전달."""

import asyncio
import json
import logging
import time

from collections import deque
from datetime import datetime, timezone
from uuid import uuid4

import psycopg2

from fastapi import (
    APIRouter,
    HTTPException,
    WebSocket,
    WebSocketDisconnect,
)
from fastapi.concurrency import run_in_threadpool
from redis.exceptions import RedisError

from app.core.auth import get_current_member_id
from app.core.coding_battle_config import is_battle_member_allowed

from app.repositories.coding_battle_disconnect_repository import (
    register_connection,
)

from app.services.coding_battle_presence import (
    BattlePresence,
    LEASE_SECONDS,
    SUPERSEDED_CLOSE_CODE,
)

from app.repositories.coding_battle_lobby_repository import (
    read_lobby,
    LobbyNotFound,
)
from app.routers.coding_battle import verify_origin

from app.services.coding_battle_matchmaking import (
    CodingBattleMatchmaking,
)

from app.services.coding_battle_queue_service import (
    get_queue_state,
)


logger = logging.getLogger(__name__)

router = APIRouter(tags=["coding-battle-websocket"])

MAX_MESSAGE_BYTES = 2048
MAX_MESSAGES_PER_WINDOW = 10
MESSAGE_WINDOW_SECONDS = 5

HEARTBEAT_TIMEOUT_SECONDS = LEASE_SECONDS
OWNERSHIP_CHECK_SECONDS = 2
AUTH_RECHECK_SECONDS = 30
STATE_REFRESH_SECONDS = 15
COUNTDOWN_REFRESH_SECONDS = 0.5
SEND_TIMEOUT_SECONDS = 3


async def send_event(
    websocket,
    event_type,
    payload,
    match_id=None,
):
    event = {
        "type": event_type,
        "event_id": str(uuid4()),
        "server_now": datetime.now(
            timezone.utc
        ).isoformat(),
        "payload": payload,
    }

    if match_id is not None:
        event["match_id"] = str(match_id)

    await asyncio.wait_for(
        websocket.send_json(event),
        timeout=SEND_TIMEOUT_SECONDS,
    )



async def send_snapshot(
    websocket,
    service,
    member_id,
    previous=None,
):
    previous = previous or {}

    state = await get_queue_state(
        service,
        member_id,
    )

    previous_queue = previous.get("queue", {})
    previous_lobby = previous.get("lobby")

    if state != previous_queue:
        event_type = {
            "waiting": "queue.joined",
            "matched": "match.found",
            "cancelled": "queue.cancelled",
        }.get(
            state["state"],
            "queue.snapshot",
        )

        await send_event(
            websocket,
            event_type,
            state,
            match_id=state.get("match_id"),
        )

    lobby = None

    match_id = state.get("match_id")

    if match_id is None:
        match_id = previous_queue.get("match_id")

    if match_id is not None:
        try:
            lobby = await run_in_threadpool(
                read_lobby,
                int(match_id),
                member_id,
            )
        except LobbyNotFound:
            if state["state"] == "matched":
                raise

    # 서버 현재 시각만 달라진 경우에는 중복 이벤트를 보내지 않는다.
    comparable = (
        {
            key: value
            for key, value in lobby.items()
            if key != "server_now"
        }
        if lobby else None
    )

    if comparable is not None and comparable != previous_lobby:
        previous_phase = (
            previous_lobby.get("state")
            if previous_lobby else None
        )

        phase = comparable["state"]

        event_type = "match.snapshot"

        if phase != previous_phase:
            event_type = {
                "countdown": "battle.countdown",
                "playing": "battle.started",
                "finishing": "battle.finishing",
                "finished": "battle.finished",
                "cancelled": "battle.cancelled",
            }.get(
                phase,
                "match.snapshot",
            )

        await send_event(
            websocket,
            event_type,
            lobby,
            match_id=match_id,
        )

    return {
        "queue": state,
        "lobby": comparable,
    }


def parse_message(message):
    if not isinstance(message, str):
        raise ValueError("Invalid message type")

    if len(message.encode("utf-8")) > MAX_MESSAGE_BYTES:
        raise ValueError("Message too large")

    payload = json.loads(message)

    if not isinstance(payload, dict):
        raise ValueError("Invalid message")

    event_type = payload.get("type")

    if event_type == "ping":
        if set(payload) != {"type"}:
            raise ValueError("Invalid ping")

    elif event_type == "session.resume":
        allowed = {"type", "match_id", "state_version"}

        if not set(payload).issubset(allowed):
            raise ValueError("Invalid resume message")

    else:
        raise ValueError("Unsupported message")

    return event_type


async def verify_connection(
    websocket,
    presence,
    member_id,
    connection_id,
):
    state = await presence.ownership(
        member_id,
        connection_id,
    )

    if state == "owned":
        return True

    # 다른 연결이 소유권을 획득한 경우만
    # 중복 연결 전용 종료 코드를 사용한다.
    code = (
        SUPERSEDED_CLOSE_CODE
        if state == "superseded"
        else 1013
    )

    await websocket.close(code=code)

    return False


@router.websocket("/api/ws/coding-battle")
async def battle_websocket(websocket: WebSocket):
    # 세션의 회원 ID만 사용한다.
    # 클라이언트가 구독할 회원 ID를 직접 선택할 수 없다.
    try:
        verify_origin(websocket)

        member_id = await run_in_threadpool(
            get_current_member_id,
            websocket,
        )

    except HTTPException:
        await websocket.close(code=1008)
        return

    except (RuntimeError, psycopg2.Error):
        await websocket.close(code=1013)
        return

    if not is_battle_member_allowed(member_id):
        await websocket.close(code=1008)
        return

    client = getattr(
        websocket.app.state,
        "battle_redis",
        None,
    )

    slots = getattr(
        websocket.app.state,
        "battle_ws_slots",
        None,
    )

    if client is None or slots is None:
        await websocket.close(code=1013)
        return

    if slots.locked():
        await websocket.close(code=1013)
        return

    await slots.acquire()

    receive_task = None
    connection_id = None
    presence = None
    confirmed_disconnect = False

    try:
        service = CodingBattleMatchmaking(client)
        presence = BattlePresence(client)

        await websocket.accept()

        connection_id = await run_in_threadpool(
            register_connection,
            presence,
            member_id,
        )

        async with client.pubsub() as pubsub:
            await pubsub.subscribe(
                service.event_channel(member_id)
            )

            previous = await send_snapshot(
                websocket,
                service,
                member_id,
            )

            last_received = time.monotonic()
            last_auth = last_received
            last_refresh = last_received
            last_ownership_check = last_received

            messages = deque()

            receive_task = asyncio.create_task(
                websocket.receive()
            )

            while True:
                now = time.monotonic()

                if (
                    now - last_ownership_check
                    >= OWNERSHIP_CHECK_SECONDS
                ):
                    if not await verify_connection(
                        websocket,
                        presence,
                        member_id,
                        connection_id,
                    ):
                        return

                    last_ownership_check = now

                if now - last_received >= HEARTBEAT_TIMEOUT_SECONDS:
                    await websocket.close(code=1001)
                    return

                if now - last_auth >= AUTH_RECHECK_SECONDS:
                    verified_member = await run_in_threadpool(
                        get_current_member_id,
                        websocket,
                    )

                    if verified_member != member_id:
                        await websocket.close(code=4003)
                        return

                    last_auth = now

                if receive_task.done():
                    incoming = receive_task.result()

                    if incoming["type"] == "websocket.disconnect":
                        # 정상 종료 또는 브라우저 이탈 프레임만
                        # 확인된 연결 종료로 분류한다.
                        confirmed_disconnect = (
                            incoming.get("code") in {1000, 1001}
                        )
                        return

                    while (
                        messages
                        and now - messages[0] >= MESSAGE_WINDOW_SECONDS
                    ):
                        messages.popleft()

                    if len(messages) >= MAX_MESSAGES_PER_WINDOW:
                        await websocket.close(code=1008)
                        return

                    messages.append(now)

                    try:
                        event_type = parse_message(
                            incoming.get("text")
                        )

                    except (ValueError, TypeError):
                        await send_event(
                            websocket,
                            "error",
                            {"code": "INVALID_MESSAGE"},
                        )

                    else:
                        # 유효한 메시지만 접속 유효시간을 갱신한다.
                        renewed = await presence.heartbeat(
                            member_id,
                            connection_id,
                        )

                        if not renewed:
                            if await verify_connection(
                                websocket,
                                presence,
                                member_id,
                                connection_id,
                            ):
                                await websocket.close(code=1013)

                            return

                        last_received = now

                        if event_type == "ping":
                            await send_event(
                                websocket,
                                "pong",
                                {},
                            )

                        elif event_type == "session.resume":
                            # 클라이언트가 보낸 경기 ID는
                            # 접근 권한의 근거로 사용하지 않는다.
                            previous = await send_snapshot(
                                websocket,
                                service,
                                member_id,
                            )

                            last_refresh = now

                    receive_task = asyncio.create_task(
                        websocket.receive()
                    )

                event = await pubsub.get_message(
                    ignore_subscribe_messages=True,
                    timeout=1.0,
                )

                now = time.monotonic()

                lobby_state = previous.get("lobby") or {}

                refresh_seconds = (
                    COUNTDOWN_REFRESH_SECONDS
                    if lobby_state.get("state") == "countdown"
                    else STATE_REFRESH_SECONDS
                )

                if (
                    event is not None
                    or now - last_refresh >= refresh_seconds
                ):
                    previous = await send_snapshot(
                        websocket,
                        service,
                        member_id,
                        previous,
                    )

                    last_refresh = now

    except WebSocketDisconnect:
        # 상태 전송 도중 클라이언트가 종료된 경우.
        # 확인되지 않은 종료는 자동 패배 근거로 사용하지 않는다.
        return

    except HTTPException as exc:
        try:
            await websocket.close(
                code=4003 if exc.status_code == 401 else 1008
            )
        except (RuntimeError, WebSocketDisconnect):
            pass

    except (
        RedisError,
        psycopg2.Error,
        RuntimeError,
        TimeoutError,
    ) as exc:
        logger.warning(
            "Battle WebSocket failure: %s",
            type(exc).__name__,
        )

        try:
            await websocket.close(code=1013)

        except (RuntimeError, WebSocketDisconnect):
            pass

    finally:
        try:
            if receive_task is not None:
                receive_task.cancel()

                await asyncio.gather(
                    receive_task,
                    return_exceptions=True,
                )

            if presence is not None and connection_id is not None:
                try:
                    await presence.disconnect(
                        member_id,
                        connection_id,
                        confirmed=confirmed_disconnect,
                    )

                except (RedisError, RuntimeError):
                    # Redis 장애 시 기존 lease 만료에 맡긴다.
                    logger.warning(
                        "Battle presence cleanup failed"
                    )

        finally:
            slots.release()
