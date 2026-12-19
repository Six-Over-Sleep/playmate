"""Game State Manager.

세션 상태는 '초기 스테이지 상태 + 명령 로그(entries)'로 완전히 결정된다. 서버는 저장된 로그를 처음부터
재실행(replay)해 같은 결과를 얻으므로, 클라이언트가 보낸 성공 여부·점수를 신뢰할 필요가 없다.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .environment import strip_ansi
from .explain import explain
from .practice import practice_environment
from .scoring import stage_score, stars
from .shell import Shell
from .stages import STAGES, TIME_ATTACK, Stage
from .validator import evaluate

MODES = ("STORY", "TIME_ATTACK", "PRACTICE")
MAX_ENTRIES = 400
ENTRY_KINDS = ("command", "hint", "reset", "skip")
MOTD = ("Welcome to Ubuntu 24.04 LTS (GNU/Linux 6.8.0-playmate-virtual x86_64)\n\n"
        " * PLAYMATE Virtual Lab — 학습용 가상 리눅스 환경입니다.\n"
        " * 입력한 명령은 실제 서버가 아닌 가상 파일 시스템에서만 실행됩니다.\n"
        " * help: 지원 명령어 목록 / man <명령어>: 사용법\n\n")


class SessionError(Exception):
    pass


@dataclass
class StageProgress:
    hints: int = 0
    commands: int = 0
    history: list[dict] = field(default_factory=list)
    learned: list[str] = field(default_factory=list)
    cleared: bool = False
    skipped: bool = False
    score: int = 0


class GameSession:
    def __init__(self, mode: str, difficulty: str | None = None, stage_id: str | None = None):
        if mode not in MODES:
            raise SessionError("지원하지 않는 게임 모드입니다.")
        self.mode = mode
        self.difficulty = difficulty
        if mode == "STORY":
            stage = STAGES.get(stage_id or "")
            if stage is None:
                raise SessionError("존재하지 않는 스테이지입니다.")
            self.stage_ids = [stage.id]
            self.difficulty = stage.difficulty
        elif mode == "TIME_ATTACK":
            if difficulty not in TIME_ATTACK:
                raise SessionError("난이도를 선택해주세요.")
            self.stage_ids = list(TIME_ATTACK[difficulty]["stages"])
        else:
            self.stage_ids = []
        self.index = 0
        self.progress: dict[str, StageProgress] = {sid: StageProgress() for sid in self.stage_ids}
        self.entries: list[dict] = []
        self.total_commands = 0
        self.finished = False
        self._load_env()

    # ----------------------------------------------------------------- state
    @property
    def stage(self) -> Stage | None:
        if not self.stage_ids or self.index >= len(self.stage_ids):
            return None
        return STAGES[self.stage_ids[self.index]]

    def _load_env(self):
        stage = self.stage
        self.env = stage.build() if stage is not None else practice_environment()
        self.shell = Shell(self.env)

    @classmethod
    def replay(cls, mode: str, difficulty: str | None, stage_id: str | None, entries: list[dict]) -> "GameSession":
        session = cls(mode, difficulty, stage_id)
        for entry in entries:
            session.apply(entry)
        return session

    def cleared_count(self) -> int:
        return sum(1 for p in self.progress.values() if p.cleared)

    # ----------------------------------------------------------------- apply
    def apply(self, entry: dict) -> dict:
        kind = entry.get("kind")
        if kind not in ENTRY_KINDS:
            raise SessionError("지원하지 않는 요청입니다.")
        if len(self.entries) >= MAX_ENTRIES:
            raise SessionError(f"한 세션의 최대 입력 횟수({MAX_ENTRIES})를 초과했습니다. 새 세션을 시작해주세요.")
        if self.finished and kind != "command":
            raise SessionError("이미 종료된 세션입니다.")
        if self.finished and self.mode == "TIME_ATTACK":
            raise SessionError("타임어택이 종료되었습니다.")
        self.entries.append({"kind": kind, **({"text": entry.get("text", "")} if kind == "command" else {})})
        if kind == "command":
            return self._command(str(entry.get("text", "")))
        if kind == "hint":
            return self._hint()
        if kind == "reset":
            return self._reset()
        return self._skip()

    def _command(self, text: str) -> dict:
        stage = self.stage
        progress = self.progress.get(stage.id) if stage else None
        before_done = progress.cleared if progress else False
        result = self.shell.execute(text)
        self.total_commands += 1 if text.strip() else 0
        events: list[str] = []
        explanation = explain(result.error_kinds) if result.exit_code != 0 else None
        if progress is not None and text.strip():
            progress.commands += 1
            if len(progress.history) < 200:
                progress.history.append({
                    "command": text[:300], "exit_code": result.exit_code,
                    "output": strip_ansi(result.output)[:600], "explanation": explanation,
                })
            for call in self.env.log[-1].calls if self.env.log else []:
                if call.exit_code == 0 and call.name not in progress.learned and "/" not in call.name:
                    progress.learned.append(call.name)
        if stage is not None and not before_done:
            if all(item["done"] for item in evaluate(self.env, stage)):
                progress.cleared = True
                progress.score = stage_score(stage.base_score, progress.hints)
                events.append("STAGE_CLEARED")
                if self.mode == "STORY":
                    self.finished = True
                else:
                    events.extend(self._advance())
        response = self._view(output=result.output, exit_code=result.exit_code, clear=result.clear,
                              explanation=explanation, events=events)
        return response

    def _advance(self) -> list[str]:
        self.index += 1
        if self.index >= len(self.stage_ids):
            self.finished = True
            return ["TIME_ATTACK_COMPLETE"]
        self._load_env()
        return ["NEXT_STAGE"]

    def _hint(self) -> dict:
        stage = self.stage
        if stage is None:
            raise SessionError("자유 실습 모드에는 힌트가 없습니다. help 와 man 을 활용하세요.")
        progress = self.progress[stage.id]
        if progress.cleared:
            raise SessionError("이미 완료한 미션입니다.")
        if progress.hints >= len(stage.hints):
            raise SessionError("더 이상 제공할 힌트가 없습니다.")
        progress.hints += 1
        return self._view(events=["HINT"])

    def _reset(self) -> dict:
        stage = self.stage
        if stage is not None and self.progress[stage.id].cleared and self.mode == "STORY":
            raise SessionError("완료한 미션은 '다시 도전'으로 새 세션을 시작하세요.")
        self._load_env()
        if stage is not None:
            progress = self.progress[stage.id]
            progress.commands = 0
            progress.history.clear()
            progress.learned.clear()
        return self._view(output=MOTD, events=["RESET"])

    def _skip(self) -> dict:
        if self.mode != "TIME_ATTACK":
            raise SessionError("타임어택에서만 건너뛸 수 있습니다.")
        stage = self.stage
        self.progress[stage.id].skipped = True
        events = ["STAGE_SKIPPED"] + self._advance()
        return self._view(output=MOTD if not self.finished else "", events=events)

    # ------------------------------------------------------------------ views
    def mission_view(self) -> dict | None:
        stage = self.stage
        if stage is None:
            if self.mode == "TIME_ATTACK" and self.finished:
                last = STAGES[self.stage_ids[-1]]
                return {"stage": last.public(), "objectives": [], "cleared": True, "hints": [], "hints_used": 0,
                        "index": len(self.stage_ids), "total": len(self.stage_ids),
                        "cleared_count": self.cleared_count()}
            return None
        progress = self.progress[stage.id]
        return {
            "stage": stage.public(),
            "objectives": evaluate(self.env, stage),
            "cleared": progress.cleared,
            "hints": list(stage.hints[:progress.hints]),
            "hints_used": progress.hints,
            "index": self.index,
            "total": len(self.stage_ids),
            "cleared_count": self.cleared_count(),
        }

    def _view(self, *, output: str = "", exit_code: int = 0, clear: bool = False,
              explanation: str | None = None, events: list[str] | None = None) -> dict:
        return {
            "output": output,
            "exit_code": exit_code,
            "clear": clear,
            "explanation": explanation,
            "events": events or [],
            "state": self.env.snapshot(),
            "mission": self.mission_view(),
            "finished": self.finished,
            "mode": self.mode,
        }

    def initial_view(self) -> dict:
        return self._view(output=MOTD)

    def stage_result(self, stage_id: str) -> dict:
        stage = STAGES[stage_id]
        progress = self.progress[stage_id]
        if not progress.cleared:
            raise SessionError("아직 완료하지 않은 미션입니다.")
        return {
            "stage_id": stage.id, "title": stage.title, "difficulty": stage.difficulty,
            "score": progress.score, "base_score": stage.base_score, "stars": stars(progress.hints),
            "hints_used": progress.hints, "command_count": progress.commands,
            "learned_commands": progress.learned,
            "history": progress.history,
            "solution": list(stage.solution),
            "concept": stage.concept,
            "simulated_note": stage.simulated_note,
        }

    def transcript(self, limit: int = 120) -> list[dict]:
        """새로고침 복원용: 현재 스테이지의 명령·출력 기록."""
        stage = self.stage or (STAGES[self.stage_ids[-1]] if self.stage_ids else None)
        if stage is None:
            return []
        return self.progress[stage.id].history[-limit:]
