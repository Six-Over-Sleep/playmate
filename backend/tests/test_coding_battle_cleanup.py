import asyncio

from unittest.mock import AsyncMock, Mock

from app.services import coding_battle_cleanup as cleanup


def candidate(match_id):
    return {
        "match_id": match_id,
        "host_member_id": 10,
    }


def test_cleanup_configuration():
    assert cleanup.CLEANUP_INTERVAL_SECONDS == 5
    assert cleanup.BATCH_SIZE == 20
    assert cleanup.WAITING_TIMEOUT_SECONDS == 120


def test_completed_match_notifies_members(monkeypatch):
    async def scenario():
        service = Mock()
        service.notify_members = AsyncMock()

        monkeypatch.setattr(
            cleanup,
            "list_candidates",
            Mock(return_value=[candidate(500)]),
        )

        operation = Mock(return_value=[10, 20])

        monkeypatch.setattr(
            cleanup,
            "cleanup_match",
            operation,
        )

        presence = Mock()

        result = await cleanup.sweep_batch(
            presence,
            service,
        )

        assert result == 0

        operation.assert_called_once_with(
            presence,
            500,
            10,
        )

        service.notify_members.assert_awaited_once_with(
            [10, 20]
        )

    asyncio.run(scenario())


def test_active_match_does_not_notify(monkeypatch):
    async def scenario():
        service = Mock()
        service.notify_members = AsyncMock()

        monkeypatch.setattr(
            cleanup,
            "list_candidates",
            Mock(return_value=[candidate(500)]),
        )

        monkeypatch.setattr(
            cleanup,
            "cleanup_match",
            Mock(return_value=[]),
        )

        await cleanup.sweep_batch(
            Mock(),
            service,
        )

        service.notify_members.assert_not_awaited()

    asyncio.run(scenario())


def test_failed_match_does_not_block_next(monkeypatch):
    async def scenario():
        service = Mock()
        service.notify_members = AsyncMock()

        monkeypatch.setattr(
            cleanup,
            "list_candidates",
            Mock(return_value=[
                candidate(500),
                candidate(501),
            ]),
        )

        operation = Mock(side_effect=[
            RuntimeError("Temporary failure"),
            [10, 20],
        ])

        monkeypatch.setattr(
            cleanup,
            "cleanup_match",
            operation,
        )

        await cleanup.sweep_batch(
            Mock(),
            service,
        )

        assert operation.call_count == 2
        service.notify_members.assert_awaited_once()

    asyncio.run(scenario())


def test_batch_cursor_advances(monkeypatch):
    async def scenario():
        service = Mock()

        monkeypatch.setattr(
            cleanup,
            "BATCH_SIZE",
            2,
        )

        listing = Mock(return_value=[
            candidate(501),
            candidate(502),
        ])

        monkeypatch.setattr(
            cleanup,
            "list_candidates",
            listing,
        )

        monkeypatch.setattr(
            cleanup,
            "cleanup_match",
            Mock(return_value=[]),
        )

        result = await cleanup.sweep_batch(
            Mock(),
            service,
            after_id=500,
        )

        assert result == 502
        listing.assert_called_once_with(500)

    asyncio.run(scenario())


def test_empty_page_resets_cursor(monkeypatch):
    async def scenario():
        monkeypatch.setattr(
            cleanup,
            "list_candidates",
            Mock(return_value=[]),
        )

        assert await cleanup.sweep_batch(
            Mock(),
            Mock(),
            after_id=1000,
        ) == 0

    asyncio.run(scenario())


def test_shutdown_skips_remaining_work(monkeypatch):
    async def scenario():
        stop = asyncio.Event()
        stop.set()

        operation = Mock()

        monkeypatch.setattr(
            cleanup,
            "list_candidates",
            Mock(return_value=[candidate(500)]),
        )

        monkeypatch.setattr(
            cleanup,
            "cleanup_match",
            operation,
        )

        await cleanup.sweep_batch(
            Mock(),
            Mock(),
            stop=stop,
        )

        operation.assert_not_called()

    asyncio.run(scenario())


def test_cleanup_loop_stops_cleanly(monkeypatch):
    async def scenario():
        stop = asyncio.Event()

        async def batch(*args, **kwargs):
            stop.set()
            return 0

        operation = AsyncMock(side_effect=batch)

        monkeypatch.setattr(
            cleanup,
            "BattlePresence",
            Mock(),
        )

        monkeypatch.setattr(
            cleanup,
            "CodingBattleMatchmaking",
            Mock(),
        )

        monkeypatch.setattr(
            cleanup,
            "sweep_batch",
            operation,
        )

        await asyncio.wait_for(
            cleanup.run_cleanup_loop(
                Mock(),
                stop,
            ),
            timeout=1,
        )

        operation.assert_awaited_once()

    asyncio.run(scenario())
