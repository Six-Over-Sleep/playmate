from unittest.mock import Mock

import pytest

from app.main import app
from app.repositories import game_overview_repository as repo
from app.services import game_overview_service as svc


def make_row(member_id, rank, position, xp, total=3):
    return {
        "member_id": member_id,
        "nickname": f"player-{member_id}",
        "rank": rank,
        "position": position,
        "xp": xp,
        "total_participants": total,
    }


def test_empty_rankings():
    result = svc.pack_overall_rankings(
        [], 1, "week", "all", 5, 0
    )
    assert result["total_participants"] == 0
    assert result["items"] == []
    assert result["me"] is None


def test_shared_rank():
    rows = [
        make_row(2, 1, 1, 100),
        make_row(3, 1, 2, 100),
        make_row(1, 3, 3, 50),
    ]

    result = svc.pack_overall_rankings(
        rows, 1, "week", "all", 5, 0
    )

    assert [r["rank"] for r in result["items"]] == [1, 1, 3]
    assert result["me"]["rank"] == 3
    assert result["me"]["xp"] == 50
    assert all(
        "member_id" not in item
        for item in result["items"]
    )


def test_my_rank_outside_page():
    rows = [
        make_row(2, 1, 1, 100, 10),
        make_row(1, 10, 10, 20, 10),
    ]

    result = svc.pack_overall_rankings(
        rows, 1, "week", "all", 1, 0
    )

    assert len(result["items"]) == 1
    assert result["me"]["rank"] == 10
    assert result["total_participants"] == 10


def test_empty_page_preserves_count():
    rows = [{
        "member_id": None,
        "total_participants": 10,
    }]

    result = svc.pack_overall_rankings(
        rows, 1, "week", "all", 5, 50
    )

    assert result["items"] == []
    assert result["total_participants"] == 10


@pytest.mark.parametrize(
    "period", ["day", "week", "month", "all"]
)
def test_query_parameters(monkeypatch, period):
    cursor = Mock()
    cursor.fetchall.return_value = []

    monkeypatch.setattr(
        svc, "_read", lambda fn: fn(cursor)
    )

    svc.overall_rankings(
        14, period, "cohort", 5, 0
    )

    query, params = cursor.execute.call_args.args

    assert query == repo.OVERALL_RANKINGS
    assert params["member_id"] == 14
    assert params["scope"] == "cohort"
    assert params["limit"] == 5

    assert set(params["sources"]) == {
        "TYPING",
        "MAZE",
        "LINUX_QUEST",
        "IT_BATTLE",
        "PYTHON_BLOCK",
        "CODING_BATTLE",
    }

    if period == "all":
        assert params["since_date"] is None
    else:
        assert params["since_date"] is not None
        assert params["since_date"] <= params["as_of"]


@pytest.mark.parametrize(
    "period", ["day", "week", "month", "all"]
)
def test_overall_api(client, monkeypatch, period):
    call = Mock(return_value={
        "items": [],
        "me": None,
        "total_participants": 0,
    })

    monkeypatch.setattr(svc, "overall_rankings", call)

    response = client.get(
        "/api/gamezone/rankings/overall"
        f"?period={period}&limit=5"
    )

    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    call.assert_called_once_with(
        1, period, "all", 5, 0
    )


def test_invalid_parameters(client):
    base = "/api/gamezone/rankings/overall"

    for query in [
        "?period=invalid",
        "?scope=invalid",
        "?limit=0",
        "?limit=51",
        "?offset=-1",
    ]:
        assert client.get(base + query).status_code == 422


def test_overall_requires_authentication(client):
    app.dependency_overrides.clear()

    assert client.get(
        "/api/gamezone/rankings/overall"
    ).status_code == 401
