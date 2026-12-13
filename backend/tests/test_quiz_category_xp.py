from backend.app.services.quiz_xp_service import calculate_award


def test_category_daily_limit():
    assert calculate_award(12, 1, 20, 0) == 12
    assert calculate_award(15, 1, 20, 12) == 8
    assert calculate_award(20, 1, 20, 20) == 0
    assert calculate_award(17, 1, 20, 0) == 17
    assert calculate_award(0, 1, 20, 0) == 0
    assert calculate_award(20, 1, 20, 25) == 0
