"""LINUX QUEST 30개 스테이지와 세션(재실행·점수·힌트·초기화·타임어택) 테스트."""
import pytest

from app.linux_quest.scoring import stage_score, stars, time_attack_bonus
from app.linux_quest.session import GameSession, SessionError
from app.linux_quest.shell import Shell
from app.linux_quest.stages import BASE_SCORE, DIFFICULTIES, STAGES, TIME_ATTACK, stages_for
from app.linux_quest.validator import evaluate, is_cleared

STAGE_IDS = sorted(STAGES)
READ_ONLY = ("systemctl is-active", "systemctl status", "cat ", "ls", "tail ", "head ", "history", "pwd", "wc ")


def play(stage, commands):
    env = stage.build()
    shell = Shell(env)
    for line in commands:
        shell.execute(line)
    return env


def test_thirty_stages_ten_per_difficulty():
    assert len(STAGES) == 30
    for difficulty in DIFFICULTIES:
        stages = stages_for(difficulty)
        assert len(stages) == 10
        assert [s.order for s in stages] == list(range(1, 11))
        assert all(s.base_score == BASE_SCORE[difficulty] for s in stages)
    assert len({s.title for s in STAGES.values()}) == 30


@pytest.mark.parametrize("stage_id", STAGE_IDS)
def test_stage_not_cleared_initially(stage_id):
    stage = STAGES[stage_id]
    assert not is_cleared(stage.build(), stage)


@pytest.mark.parametrize("stage_id", STAGE_IDS)
def test_stage_solution_clears(stage_id):
    stage = STAGES[stage_id]
    env = play(stage, stage.solution)
    missing = [o["id"] for o in evaluate(env, stage) if not o["done"]]
    assert missing == []


@pytest.mark.parametrize("stage_id", [sid for sid in STAGE_IDS if STAGES[sid].alternatives])
def test_stage_alternative_solutions_clear(stage_id):
    stage = STAGES[stage_id]
    for alternative in stage.alternatives:
        assert is_cleared(play(stage, alternative), stage), alternative


@pytest.mark.parametrize("stage_id", STAGE_IDS)
def test_typing_commands_without_effect_does_not_clear(stage_id):
    """명령어 이름만 입력하거나 --help 만 보는 것으로는 클리어되지 않는다."""
    stage = STAGES[stage_id]
    names = sorted({line.split()[0] for line in stage.solution if line.split()})
    noise = [f"{name} --help" for name in names] + ["echo done", "history", "ls"]
    assert not is_cleared(play(stage, noise), stage)


@pytest.mark.parametrize("stage_id", STAGE_IDS)
def test_partial_solution_does_not_clear(stage_id):
    """마지막 단계를 빼면 (상태 변화가 덜 되었으므로) 클리어되면 안 된다."""
    stage = STAGES[stage_id]
    lines = list(stage.solution)
    # 끝부분의 '확인용' 조회 명령은 상태를 바꾸지 않으므로 제외하고, 마지막 실제 작업을 뺀다.
    while len(lines) > 1 and lines[-1].startswith(READ_ONLY):
        lines.pop()
    if len(lines) < 2:
        pytest.skip("단일 명령 스테이지")
    assert not is_cleared(play(stage, lines[:-1]), stage)


@pytest.mark.parametrize("line", ["mkdir workspace", "mkdir ./workspace", "mkdir /home/player/workspace",
                                  "mkdir -p workspace"])
def test_easy04_accepts_equivalent_mkdir(line):
    stage = STAGES["easy-04"]
    env = play(stage, [line])
    done = {o["id"]: o["done"] for o in evaluate(env, stage)}
    assert any(done.values())


def test_wrong_answer_report_rejected_normal06():
    stage = STAGES["normal-06"]
    lines = [line for line in stage.solution]
    wrong = [line.replace("ERROR_COUNT", "999") for line in lines]
    env = play(stage, wrong)
    # 해결 명령을 흉내만 내고 잘못된 결과를 보고하면 통과하면 안 된다(보고 값 검증).
    if wrong != lines:
        assert not is_cleared(env, stage)


def test_public_stage_hides_checks_and_solution():
    for stage in STAGES.values():
        public = stage.public()
        text = repr(public)
        assert "checks" not in public and "solution" not in public
        for line in stage.solution:
            if " " in line and len(line) > 12:
                assert line not in text


def test_gcc_and_make_marked_simulated():
    assert STAGES["hard-08"].simulated_note and STAGES["hard-09"].simulated_note


# ------------------------------------------------------------------ scoring
def test_scoring_rules():
    assert stage_score(100, 0) == 100
    assert stage_score(200, 2) == 180
    assert stage_score(100, 20) == 0
    assert [stars(0), stars(1), stars(2), stars(5)] == [3, 2, 1, 1]
    assert time_attack_bonus(120, 5, 5) == 120
    assert time_attack_bonus(120, 4, 5) == 0


# ------------------------------------------------------------------ session
def test_story_session_hint_score_and_result():
    stage = STAGES["easy-04"]
    session = GameSession("STORY", stage_id=stage.id)
    view = session.apply({"kind": "hint"})
    assert view["mission"]["hints_used"] == 1 and len(view["mission"]["hints"]) == 1
    view = None
    for line in stage.solution:
        view = session.apply({"kind": "command", "text": line})
    assert "STAGE_CLEARED" in view["events"] and session.finished
    result = session.stage_result(stage.id)
    assert result["score"] == 90 and result["stars"] == 2 and result["hints_used"] == 1
    assert result["command_count"] == len(stage.solution)
    with pytest.raises(SessionError):
        session.apply({"kind": "hint"})


def test_typos_do_not_reduce_score():
    stage = STAGES["easy-01"]
    session = GameSession("STORY", stage_id=stage.id)
    for line in ["pwdd", "whomai", "ls --nope"] + list(stage.solution):
        session.apply({"kind": "command", "text": line})
    assert session.stage_result(stage.id)["score"] == 100


def test_error_explanation_is_provided():
    session = GameSession("STORY", stage_id="easy-01")
    view = session.apply({"kind": "command", "text": "cat nope.txt"})
    assert view["exit_code"] == 1 and view["explanation"]


def test_replay_is_deterministic():
    stage = STAGES["hard-10"]
    entries = [{"kind": "command", "text": line} for line in stage.solution]
    a = GameSession.replay("STORY", None, stage.id, entries)
    b = GameSession.replay("STORY", None, stage.id, entries)
    assert a.finished and b.finished
    assert a.env.snapshot() == b.env.snapshot()
    assert a.stage_result(stage.id) == b.stage_result(stage.id)


def test_reset_restores_initial_state_and_keeps_hints():
    stage = STAGES["easy-09"]
    session = GameSession("STORY", stage_id=stage.id)
    initial = session.env.snapshot()["files"]
    session.apply({"kind": "hint"})
    session.apply({"kind": "command", "text": "rm -rf ~/*"})
    assert session.env.snapshot()["files"] != initial
    session.apply({"kind": "reset"})
    assert session.env.snapshot()["files"] == initial
    assert session.progress[stage.id].hints == 1 and session.progress[stage.id].commands == 0


@pytest.mark.parametrize("difficulty", DIFFICULTIES)
def test_time_attack_full_run(difficulty):
    session = GameSession("TIME_ATTACK", difficulty)
    ids = TIME_ATTACK[difficulty]["stages"]
    assert session.stage_ids == list(ids)
    events = []
    for sid in ids:
        for line in STAGES[sid].solution:
            events.extend(session.apply({"kind": "command", "text": line})["events"])
    assert session.finished and session.cleared_count() == len(ids)
    assert events.count("STAGE_CLEARED") == len(ids) and events[-1] == "TIME_ATTACK_COMPLETE"
    with pytest.raises(SessionError):
        session.apply({"kind": "command", "text": "pwd"})


def test_time_attack_skip_and_same_mission_set():
    a = GameSession("TIME_ATTACK", "EASY")
    b = GameSession("TIME_ATTACK", "EASY")
    assert a.stage_ids == b.stage_ids
    view = a.apply({"kind": "skip"})
    assert "STAGE_SKIPPED" in view["events"] and a.index == 1
    with pytest.raises(SessionError):
        GameSession("STORY", stage_id="easy-01").apply({"kind": "skip"})


def test_practice_mode_has_no_hints_or_mission():
    session = GameSession("PRACTICE")
    view = session.apply({"kind": "command", "text": "mkdir lab && cd lab && touch a"})
    assert view["mission"] is None and view["exit_code"] == 0
    assert any(f["path"] == "/home/player/lab/a" for f in view["state"]["files"])
    with pytest.raises(SessionError):
        session.apply({"kind": "hint"})
    session.apply({"kind": "reset"})
    assert not any(f["path"].startswith("/home/player/lab") for f in session.env.snapshot()["files"])


def test_entry_limit():
    session = GameSession("PRACTICE")
    for _ in range(400):
        session.apply({"kind": "command", "text": "true"})
    with pytest.raises(SessionError):
        session.apply({"kind": "command", "text": "true"})


def test_invalid_mode_and_stage():
    with pytest.raises(SessionError):
        GameSession("ARCADE")
    with pytest.raises(SessionError):
        GameSession("STORY", stage_id="easy-99")
    with pytest.raises(SessionError):
        GameSession("TIME_ATTACK", "IMPOSSIBLE")
