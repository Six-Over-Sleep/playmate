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
