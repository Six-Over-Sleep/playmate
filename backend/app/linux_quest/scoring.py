"""Score Calculator. 학습 모드에서는 오타·오류로 감점하지 않고 힌트만 차감한다."""
from __future__ import annotations

HINT_PENALTY = 10


def stage_score(base: int, hints_used: int) -> int:
    return max(0, base - HINT_PENALTY * max(0, hints_used))


def stars(hints_used: int) -> int:
    if hints_used <= 0:
        return 3
    if hints_used == 1:
        return 2
    return 1


def time_attack_bonus(remaining_seconds: int, cleared: int, total: int) -> int:
    """모든 미션을 끝낸 경우에만 남은 시간(초)만큼 보너스."""
    if cleared < total:
        return 0
    return max(0, int(remaining_seconds))
