import pytest

from app.core.coding_battle_config import (
    is_battle_enabled,
    is_battle_member_allowed,
)


@pytest.fixture(autouse=True)
def production_env(monkeypatch):
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("PLAYMATE_BATTLE_ENABLED", "1")
    monkeypatch.setenv("PLAYMATE_BATTLE_ACCESS_MODE", "public")
    monkeypatch.delenv("PLAYMATE_BATTLE_BETA_MEMBERS", raising=False)


def test_public_startup_without_beta_members():
    assert is_battle_enabled("production", "1", None, "public")


@pytest.mark.parametrize("member_id", [1, 14, 38, 1000, 2**63 - 1])
def test_public_member_access(member_id):
    assert is_battle_member_allowed(member_id)


@pytest.mark.parametrize("member_id", [0, -1, None, True, "14", 2**63])
def test_invalid_member_denied(member_id):
    assert not is_battle_member_allowed(member_id)


def test_public_kill_switch(monkeypatch):
    monkeypatch.setenv("PLAYMATE_BATTLE_ENABLED", "0")
    assert not is_battle_member_allowed(14)


def test_unknown_mode_fails_closed(monkeypatch):
    monkeypatch.setenv("PLAYMATE_BATTLE_ACCESS_MODE", "invalid")
    assert not is_battle_member_allowed(14)


def test_beta_policy_preserved(monkeypatch):
    monkeypatch.setenv("PLAYMATE_BATTLE_ACCESS_MODE", "beta")
    monkeypatch.setenv("PLAYMATE_BATTLE_BETA_MEMBERS", "14,38")

    assert is_battle_member_allowed(14)
    assert is_battle_member_allowed(38)
    assert not is_battle_member_allowed(99)


def test_default_mode_remains_beta(monkeypatch):
    monkeypatch.delenv("PLAYMATE_BATTLE_ACCESS_MODE")
    assert not is_battle_member_allowed(14)


def test_unknown_environment_denied(monkeypatch):
    monkeypatch.setenv("APP_ENV", "staging")
    assert not is_battle_member_allowed(14)
