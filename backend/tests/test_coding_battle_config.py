import pytest

from app.core.coding_battle_config import (
    is_battle_enabled,
)


@pytest.mark.parametrize(
    "environment,flag,expected",
    [
        ("development", "1", True),
        ("test", "1", True),
        ("development", "0", False),
        ("development", None, False),
        ("development", "true", False),
        ("production", "1", False),
        ("production", "0", False),
        ("staging", "1", False),
        ("prod", "1", False),
        ("", "1", False),
        (None, "1", False),
    ],
)
def test_battle_feature_flag(
    environment,
    flag,
    expected,
):
    assert is_battle_enabled(
        environment,
        flag,
    ) is expected


def test_production_beta_enabled():
    assert is_battle_enabled("production", "1", "10,20")
    assert not is_battle_enabled("production", "0", "10,20")
    assert not is_battle_enabled("production", "1", "")
    assert not is_battle_enabled("production", "1", "10,10")
    assert not is_battle_enabled("production", "1", "invalid")


def test_production_beta_member_access(monkeypatch):
    from app.core.coding_battle_config import is_battle_member_allowed

    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("PLAYMATE_BATTLE_ENABLED", "1")
    monkeypatch.setenv("PLAYMATE_BATTLE_BETA_MEMBERS", "10,20")

    assert is_battle_member_allowed(10)
    assert is_battle_member_allowed(20)
    assert not is_battle_member_allowed(30)

    monkeypatch.setenv("PLAYMATE_BATTLE_ENABLED", "0")
    assert not is_battle_member_allowed(10)


def test_production_xp_disabled(monkeypatch):
    from unittest.mock import Mock
    from app.services.coding_battle_xp_service import award

    monkeypatch.setenv("APP_ENV", "production")

    cursor = Mock()

    result = award(
        cursor,
        member_id=10,
        match_id=1,
        difficulty=1,
        at=None,
    )

    assert result.status == "DISABLED"
    assert result.amount == 0
    cursor.execute.assert_not_called()
