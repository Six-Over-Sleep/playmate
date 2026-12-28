"""스테이지 정의 구조. 스테이지 내용은 easy/normal/hard 모듈의 데이터로 분리한다.

공개 필드(title, story, objectives의 text, hints는 요청 시 1개씩)만 API로 내보내고,
``checks``(채점 규칙)와 ``solution``(추천 해법, 클리어 후 공개)은 서버에만 둔다.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

from ..environment import Environment, base_environment

DIFFICULTIES = ("EASY", "NORMAL", "HARD")
BASE_SCORE = {"EASY": 100, "NORMAL": 200, "HARD": 300}
DIFFICULTY_META = {
    "EASY": {"code": "EASY", "title": "Junior Developer", "label": "초보 개발자",
             "focus": "기본 파일 및 디렉터리 관리", "estimate": "스테이지당 3~5분",
             "commands": ["pwd", "ls", "cd", "mkdir", "touch", "cat", "cp", "mv", "rm"]},
    "NORMAL": {"code": "NORMAL", "title": "System Engineer", "label": "시스템 엔지니어",
               "focus": "권한, 로그, 프로세스 관리", "estimate": "스테이지당 5~8분",
               "commands": ["grep", "find", "chmod", "sort", "uniq", "wc", "tar", "ps", "kill"]},
    "HARD": {"code": "HARD", "title": "DevOps Master", "label": "시니어 DevOps 엔지니어",
             "focus": "장애 대응 및 복합 명령어", "estimate": "스테이지당 8~15분",
             "commands": ["systemctl", "journalctl", "df", "du", "kill -9", "tar -x", "gcc", "make"]},
}


@dataclass(frozen=True)
class Objective:
    id: str
    text: str
    checks: tuple[dict, ...]


@dataclass(frozen=True)
class Stage:
    id: str
    difficulty: str
    order: int
    title: str
    sender: str
    sender_role: str
    story: str
    objectives: tuple[Objective, ...]
    hints: tuple[str, ...]
    commands: tuple[str, ...]
    concept: str
    solution: tuple[str, ...]
    setup: Callable[[Environment], None]
    start_cwd: str = "/home/player"
    tags: tuple[str, ...] = ()
    simulated_note: str | None = None
    alternatives: tuple[tuple[str, ...], ...] = field(default_factory=tuple)

    @property
    def base_score(self) -> int:
        return BASE_SCORE[self.difficulty]

    def build(self) -> Environment:
        env = base_environment()
        self.setup(env)
        env.cwd = self.start_cwd
        env.oldpwd = self.start_cwd
        env.visited = {self.start_cwd}
        env.clock += 60
        return env

    def public(self) -> dict:
        return {
            "id": self.id, "difficulty": self.difficulty, "order": self.order, "title": self.title,
            "sender": self.sender, "sender_role": self.sender_role, "story": self.story,
            "objectives": [{"id": o.id, "text": o.text} for o in self.objectives],
            "commands": list(self.commands), "hint_count": len(self.hints),
            "base_score": self.base_score, "simulated_note": self.simulated_note, "tags": list(self.tags),
        }


def _load() -> dict[str, Stage]:
    from . import easy, hard, normal
    stages = {}
    for module in (easy, normal, hard):
        for stage in module.STAGES:
            if stage.id in stages:
                raise ValueError(f"duplicate stage {stage.id}")
            stages[stage.id] = stage
    return stages


STAGES: dict[str, Stage] = _load()

TIME_ATTACK = {
    "EASY": {"stages": ("easy-04", "easy-05", "easy-07", "easy-08", "easy-09"), "limit_seconds": 360},
    "NORMAL": {"stages": ("normal-01", "normal-03", "normal-04", "normal-06", "normal-09"), "limit_seconds": 540},
    "HARD": {"stages": ("hard-03", "hard-04", "hard-05", "hard-07", "hard-08"), "limit_seconds": 780},
}


def stages_for(difficulty: str) -> list[Stage]:
    return sorted((s for s in STAGES.values() if s.difficulty == difficulty), key=lambda s: s.order)


def get_stage(stage_id: str) -> Stage | None:
    return STAGES.get(stage_id)
