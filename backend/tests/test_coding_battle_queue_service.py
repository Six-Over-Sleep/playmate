import asyncio

from contextlib import contextmanager
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest

from app.core.db_connect import (
    CommitOutcomeUnknownError,
)

from app.repositories.coding_battle_match_repository import (
    MatchCreationRejected,
)

from app.services import (
    coding_battle_queue_service as queue,
)


def prepare(monkeypatch, failure=None, commit_failure=False):
    identifier = str(uuid4())

    reservation = {
        "state": "reserved",
        "reservation_id": identifier,
        "difficulty": "easy",
        "players": [
            {"member_id": "1"},
            {"member_id": "2"},
        ],
    }

    service = Mock()

    service.get_reservation = AsyncMock(
        return_value=reservation
    )

    service.confirm = AsyncMock(
        return_value={"state": "matched"}
    )

    service.release = AsyncMock(
        return_value={"state": "released"}
    )

    @contextmanager
    def cursor_context(**kwargs):
        yield Mock()

        if commit_failure:
            raise CommitOutcomeUnknownError(
                "Commit response lost"
            )

    monkeypatch.setattr(
        queue,
        "db_cursor",
        cursor_context,
    )

    persist = Mock(
        return_value={
            "state": "matched",
            "match_id": "500",
        },
        side_effect=failure,
    )

    monkeypatch.setattr(
        queue,
        "create_reserved_match",
        persist,
    )

    return service, identifier, persist


def test_confirm_after_commit(monkeypatch):
    service, identifier, persist = prepare(
        monkeypatch,
    )

    result = asyncio.run(
        queue.resolve_reservation(
            service,
            identifier,
        )
    )

    assert result["match_id"] == "500"

    service.confirm.assert_awaited_once_with(
        identifier,
        500,
    )

    service.release.assert_not_awaited()


@pytest.mark.parametrize(
    "failure",
    [
        MatchCreationRejected("Inactive member"),
        LookupError("No published problem"),
    ],
)
def test_known_rejection_releases(
    monkeypatch,
    failure,
):
    service, identifier, _ = prepare(
        monkeypatch,
        failure=failure,
    )

    result = asyncio.run(
        queue.resolve_reservation(
            service,
            identifier,
        )
    )

    assert result["state"] == "released"

    service.release.assert_awaited_once_with(
        identifier
    )

    service.confirm.assert_not_awaited()


def test_unknown_commit_preserves_reservation(
    monkeypatch,
):
    service, identifier, _ = prepare(
        monkeypatch,
        commit_failure=True,
    )

    with pytest.raises(CommitOutcomeUnknownError):
        asyncio.run(
            queue.resolve_reservation(
                service,
                identifier,
            )
        )

    service.release.assert_not_awaited()
    service.confirm.assert_not_awaited()


def test_unexpected_error_preserves_reservation(
    monkeypatch,
):
    service, identifier, _ = prepare(
        monkeypatch,
        failure=KeyError("Unexpected snapshot"),
    )

    with pytest.raises(KeyError):
        asyncio.run(
            queue.resolve_reservation(
                service,
                identifier,
            )
        )

    service.release.assert_not_awaited()
    service.confirm.assert_not_awaited()


def test_released_reservation_not_persisted(
    monkeypatch,
):
    service, identifier, persist = prepare(
        monkeypatch,
    )

    service.get_reservation.return_value = {
        "state": "released",
    }

    result = asyncio.run(
        queue.resolve_reservation(
            service,
            identifier,
        )
    )

    assert result["state"] == "released"
    persist.assert_not_called()


def test_public_state_excludes_private_data():
    result = queue.public_queue_state({
        "state": "waiting",
        "ticket_id": str(uuid4()),
        "players": ["1", "2"],
        "reservation_id": "PRIVATE",
        "answer_key": "SECRET",
    })

    assert set(result) == {
        "state",
        "ticket_id",
    }


def test_database_match_recovered(monkeypatch):
    service = Mock()

    service.status = AsyncMock(
        return_value={"state": "idle"}
    )

    monkeypatch.setattr(
        queue,
        "find_active_match",
        Mock(return_value={
            "state": "matched",
            "match_id": "500",
            "difficulty": "easy",
        }),
    )

    result = asyncio.run(
        queue.get_queue_state(
            service,
            1,
        )
    )

    assert result["match_id"] == "500"

    service.status.assert_not_awaited()
