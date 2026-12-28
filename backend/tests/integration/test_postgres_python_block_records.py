"""Code Shuffle(python-block) 개인 기록·랭킹 API 실제 PostgreSQL 통합 테스트(5단계).

환경 변수·복제 DB 규칙은 test_postgres_python_block_api.py와 같다. 요구 항목 번호(G-n)를 docstring에 적었다.
"""
from __future__ import annotations

import uuid
from datetime import timedelta

import pytest

from app.core.db_connect import db_cursor
from app.python_block import bank as bank_module
from app.python_block import scoring
from app.python_block.bank import load_bank
from app.repositories import python_block_repository as repo
from app.services import python_block_readiness as readiness
from app.services import python_block_service as service

from backend.tests.integration.test_postgres_python_block_api import (  # noqa: F401  (픽스처 재사용)
    MIN_ENV,
    Api,
    _retired,
    _service_env,
    answer_order,
    clone_db,
    full_template,
    insert_started_run,
    issue_of,
    member,
    new_member,
    pb,
    query,
    run_row,
    run_script,
    scalar,
    started,
    total_xp,
    wrong_order,
)
from backend.tests.local_test_db import require_local_test_db_url

ACTIVE = {"EASY": 400, "NORMAL": 350, "HARD": 250}  # 7단계 문제은행의 활성 문제 수
EMPTY = {"finished_count": 0, "cleared_count": 0, "failed_count": 0, "expired_count": 0, "abandoned_count": 0,
         "clear_rate": 0.0, "best_score": None, "fastest_clear_ms": None, "submission_count": 0,
         "correct_submission_count": 0, "submission_accuracy": 0.0, "xp_awarded": 0}


def play(url, member_id, problem_id, status, *, wrong=0, ranked=True, elapsed_ms=10_000, score=None,
         finished_at=None) -> int:
    """서비스의 저장소·종료 함수로 끝난 경기를 만든다(DB 트리거·XP 확정 포함). score는 순위 배치용 덮어쓰기."""
    run_id = insert_started_run(url, member_id, seconds_ago=40, problem_id=problem_id, is_ranked=ranked)
    with db_cursor(commit=True) as cursor:
        def submit(correct):
            run = repo.lock_run(cursor, run_id, member_id)
            assert repo.insert_attempt(cursor, run_id=run_id, member_id=member_id,
                                       attempt_no=run["attempts_used"] + 1, request_id=str(uuid.uuid4()),
                                       order=["A" * 12], is_correct=correct, points=0, elapsed_ms=1,
                                       submitted_at=run["started_at"])
            return run

        for _ in range(wrong):
            submit(False)
            repo.record_wrong(cursor, run_id)
        run = submit(status == "CLEARED") if status in ("CLEARED", "FAILED") else repo.lock_run(cursor, run_id,
                                                                                               member_id)
        now = finished_at or run["started_at"] + timedelta(milliseconds=elapsed_ms)
        if status == "CLEARED":
            remaining = scoring.remaining_ms(now, run["deadline_at"])
            points = scoring.clear_score(remaining_ms=remaining, time_limit_ms=run["time_limit_ms"],
                                         previous_wrong=run["attempts_used"])
            service._finish(cursor, run, status, now, score=points if score is None else score, remaining=remaining)
        else:
            service._finish(cursor, run, status, now)
    return run_id


def records(member_id, /, **params):
    response = Api(member_id).request("GET", "/me/records", params=params)
    assert response.status_code == 200, response.text
    return response.json()


def rankings(member_id, /, **params):
    response = Api(member_id).request("GET", "/rankings", params=params)
    assert response.status_code == 200, response.text
    return response.json()


def progress_of(body, difficulty):
    return next(item for item in body["progress"]["difficulties"] if item["difficulty"] == difficulty)


# ================================================================ 개인 기록

def test_new_member_has_empty_records(pb, member):
    """G-4: 기록 없는 회원은 0·0.0·null, 문제는 모두 남음, 랭킹 me=null."""
    body = records(member)
    assert body["summary"] == {"all": EMPTY, "ranked": {**EMPTY, "total_score": 0}, "practice": EMPTY}
    assert body["runs"] == {"items": [], "total": 0, "limit": 20, "offset": 0}
    for item in body["progress"]["difficulties"]:
        assert item["active_count"] == item["remaining_count"] == ACTIVE[item["difficulty"]]
        assert item["attempted_count"] == item["cleared_count"] == 0
    assert rankings(member) == {"difficulty": "ALL", "score_policy_version": 1, "total_participants": 0,
                                "items": [], "me": None}


def test_summary_counts_rates_time_and_xp(pb, member):
    """G-5~9: 공식·연습 분리, 상태별 수, 비율, 실패가 최단 시간·최고 점수에 섞이지 않음, 실제 지급 XP."""
    win = play(pb, member, "pb-0001", "CLEARED", wrong=1, elapsed_ms=20_000)      # EASY 공식
    play(pb, member, "pb-0002", "FAILED", wrong=2, elapsed_ms=1_000)
    play(pb, member, "pb-0003", "ABANDONED", elapsed_ms=500)
    play(pb, member, "pb-0011", "EXPIRED", wrong=1, finished_at=None)             # NORMAL 공식
    fast = play(pb, member, "pb-0001", "CLEARED", ranked=False, elapsed_ms=5_000)  # 연습이 더 빠르고 높다
    play(pb, member, "pb-0001", "FAILED", wrong=2, ranked=False, elapsed_ms=2_000)
    summary = records(member)["summary"]

    ranked = summary["ranked"]
    assert [ranked[f"{k}_count"] for k in ("finished", "cleared", "failed", "expired", "abandoned")] == [4, 1, 1, 1, 1]
    assert ranked["clear_rate"] == 25.0
    assert (ranked["submission_count"], ranked["correct_submission_count"]) == (2 + 3 + 0 + 1, 1)
    assert ranked["submission_accuracy"] == 16.7
    assert ranked["fastest_clear_ms"] == 20_000
    assert ranked["best_score"] == ranked["total_score"] == run_row(pb, win)["score"]
    assert ranked["xp_awarded"] == total_xp(pb, member) == 10

    practice = summary["practice"]
    assert (practice["finished_count"], practice["cleared_count"], practice["failed_count"]) == (2, 1, 1)
    assert practice["fastest_clear_ms"] == 5_000 and practice["best_score"] == run_row(pb, fast)["score"]
    assert practice["xp_awarded"] == 0 and "total_score" not in practice

    everything = summary["all"]
    assert everything["finished_count"] == 6 and everything["clear_rate"] == 33.3
    assert everything["fastest_clear_ms"] == 5_000 and everything["best_score"] > ranked["best_score"]
    assert everything["submission_count"] == scalar(
        pb, "SELECT count(*) FROM game_attempts WHERE member_id = %s", (member,))

    normal = records(member, difficulty="NORMAL")
    assert normal["summary"]["all"]["finished_count"] == normal["summary"]["all"]["expired_count"] == 1
    assert normal["summary"]["ranked"]["best_score"] is None and normal["runs"]["total"] == 1


def test_records_filters_pages_and_order(pb, member):
    """G-18: 종료 시각 내림차순·동률은 match_id 내림차순, 필터별 total, 페이지 이어짐."""
    same = scalar(pb, "SELECT clock_timestamp() - INTERVAL '10 seconds'")
    ids = [play(pb, member, f"pb-{n:04d}", "ABANDONED", finished_at=same) for n in (1, 2, 11)]
    latest = play(pb, member, "pb-0001", "ABANDONED", ranked=False, finished_at=same + timedelta(seconds=1))
    expected = [latest, *sorted(ids, reverse=True)]
    first, second = records(member, limit=3), records(member, limit=3, offset=3)
    assert [r["run_id"] for r in first["runs"]["items"] + second["runs"]["items"]] == expected
    assert first["runs"]["total"] == second["runs"]["total"] == 4
    assert records(member, offset=100)["runs"]["items"] == []
    ranked, practice = records(member, mode="RANKED"), records(member, mode="PRACTICE")
    assert ranked["runs"]["total"] == 3 and practice["runs"]["total"] == 1
    assert [r["run_id"] for r in practice["runs"]["items"]] == [latest]
    assert ranked["summary"] == practice["summary"]  # 요약은 mode와 무관하게 공식·연습을 모두 준다
    both = records(member, mode="RANKED", difficulty="EASY")
    assert both["runs"]["total"] == len(both["runs"]["items"]) == 2


def test_records_only_show_and_expire_own_runs(pb, member):
    """G-3: member_id를 넘겨도 자기 기록만 보인다. 자기 만료 경기만 확정하고 남의 만료·자기 진행 경기는 그대로."""
    other = new_member(pb)
    play(pb, other, "pb-0001", "CLEARED")
    others_late = insert_started_run(pb, other, seconds_ago=61, problem_id="pb-0002")
    mine_late = insert_started_run(pb, member, seconds_ago=61, problem_id="pb-0003")
    body = records(member, member_id=other)
    assert [r["run_id"] for r in body["runs"]["items"]] == [mine_late]
    assert body["runs"]["items"][0]["run_status"] == "EXPIRED"
    assert run_row(pb, mine_late)["run_status"] == "EXPIRED"
    assert run_row(pb, others_late)["run_status"] == "RUNNING"
    live = started(Api(member))
    assert records(member)["runs"]["total"] == 1 and run_row(pb, live)["run_status"] == "RUNNING"


def test_progress_uses_active_problems_and_keeps_retired_scores(pb, member, monkeypatch):
    """G-10: 진행률은 활성 문제 기준(진행 중 공식 경기도 도전 사용), retired 문제의 과거 점수는 기록·랭킹에 유지."""
    old = play(pb, member, "pb-0001", "CLEARED")
    play(pb, member, "pb-0002", "FAILED", wrong=2)
    play(pb, member, "pb-0002", "CLEARED", ranked=False)
    insert_started_run(pb, member, seconds_ago=1, problem_id="pb-0003")
    easy = {"difficulty": "EASY", "active_count": 400, "attempted_count": 3, "cleared_count": 1,
            "remaining_count": 397}
    assert progress_of(records(member), "EASY") == easy
    real = load_bank()
    problems = {**real.problems, "pb-0001": _retired(real.problems["pb-0001"]),
                "pb-0010": _retired(real.problems["pb-0010"])}
    monkeypatch.setattr(bank_module, "_CACHE", type(real)(problems=problems, files=real.files))
    body = records(member)
    assert progress_of(body, "EASY") == {"difficulty": "EASY", "active_count": 398, "attempted_count": 2,
                                         "cleared_count": 0, "remaining_count": 396}
    score = run_row(pb, old)["score"]
    assert body["summary"]["ranked"]["total_score"] == score
    assert rankings(member)["me"]["total_score"] == score


def test_records_survive_bank_error_and_unpublished_game(pb, member, monkeypatch):
    """G-21·F: 문제은행 오류면 진행률만 확인 불가. DRAFT에서도 기록·랭킹 조회 가능."""
    play(pb, member, "pb-0001", "CLEARED")
    query(pb, "UPDATE games SET status = 'DRAFT' WHERE slug = 'python-block'")
    monkeypatch.setattr(bank_module, "_CACHE", None)
    monkeypatch.setattr(bank_module, "PROBLEMS_DIR", bank_module.PROBLEMS_DIR / "missing")
    readiness.clear_cache()
    body = records(member)
    assert body["progress"]["available"] is False and body["progress"]["reason"] == "BANK_INVALID"
    assert body["progress"]["difficulties"] == [] and body["runs"]["total"] == 1
    assert rankings(member)["me"]["rank"] == 1


def test_missing_082_returns_reason(monkeypatch):
    """G-20: 082 미적용이면 두 API 모두 503 SCHEMA_MISSING."""
    with clone_db(require_local_test_db_url(MIN_ENV)) as url, _service_env(monkeypatch, url):
        api = Api(new_member(url))
        for path in ("/me/records", "/rankings"):
            response = api.get(path)
            assert response.status_code == 503 and response.json()["code"] == "SCHEMA_MISSING"


# ================================================================ 랭킹

def test_ranking_scope_ties_and_exclusions(pb):
    """G-11·12·14·15: 난이도별·전체 합계, 공동 순위(1,1,3), 실패·연습·탈퇴 회원 제외, 연습 반복은 점수 불변."""
    a, b, c, gone, loser = (new_member(pb) for _ in range(5))
    play(pb, a, "pb-0001", "CLEARED", score=120)
    play(pb, a, "pb-0011", "CLEARED", score=100)
    play(pb, b, "pb-0001", "CLEARED", score=110)
    play(pb, b, "pb-0002", "CLEARED", score=110)
    play(pb, c, "pb-0001", "CLEARED", score=130)
    play(pb, gone, "pb-0001", "CLEARED", score=150)
    query(pb, "UPDATE members SET member_status = 'WITHDRAWN' WHERE member_id = %s", (gone,))
    for status in ("FAILED", "ABANDONED", "EXPIRED"):
        play(pb, loser, {"FAILED": "pb-0001", "ABANDONED": "pb-0002", "EXPIRED": "pb-0003"}[status], status,
             wrong=2 if status == "FAILED" else 0)
    for _ in range(3):
        play(pb, loser, "pb-0001", "CLEARED", ranked=False)
        play(pb, c, "pb-0001", "CLEARED", ranked=False)
    query(pb, "UPDATE members SET nickname = NULL WHERE member_id = %s", (c,))

    body = rankings(c)
    assert body["total_participants"] == 3
    assert [(i["rank"], i["total_score"], i["cleared_count"], i["best_score"]) for i in body["items"]] == [
        (1, 220, 2, 120), (1, 220, 2, 110), (3, 130, 1, 130)]
    assert body["me"] == body["items"][2] and body["me"]["is_me"] is True and body["me"]["nickname"] == "회원"
    assert [i["is_me"] for i in body["items"]] == [False, False, True]
    assert rankings(loser)["me"] is None

    easy = rankings(a, difficulty="EASY")
    assert [(i["rank"], i["total_score"]) for i in easy["items"]] == [(1, 220), (2, 130), (3, 120)]
    assert easy["me"]["rank"] == 3
    normal = rankings(b, difficulty="NORMAL")
    assert normal["total_participants"] == 1 and normal["me"] is None
    assert rankings(a, difficulty="HARD")["items"] == []


def test_my_rank_outside_top_50(pb):
    """G-13: 53명 중 최하위도 실제 순위로 me를 받고, 목록은 50명까지."""
    members = [new_member(pb) for _ in range(53)]
    for index, member_id in enumerate(members):
        play(pb, member_id, "pb-0001", "CLEARED", score=150 - min(index, 51))  # 마지막 두 명은 동점
    body = rankings(members[-1])
    assert body["total_participants"] == 53 and len(body["items"]) == 50
    assert not any(item["is_me"] for item in body["items"])
    assert body["me"]["rank"] == 52 and body["me"]["total_score"] == 99
    assert rankings(members[-2])["me"]["rank"] == 52
    assert [item["rank"] for item in body["items"]] == list(range(1, 51))


def test_other_games_do_not_mix(pb, member):
    """G-16: 다른 게임(LINUX QUEST)의 확정 점수·제출은 기록·랭킹에 들어오지 않는다."""
    play(pb, member, "pb-0001", "CLEARED", score=120)
    match_id = scalar(pb, """
        INSERT INTO game_matches (game_id, game_mode, host_member_id, status, max_players, started_at, finished_at)
        SELECT game_id, 'SOLO', %s, 'FINISHED', 1, now(), now() FROM games WHERE slug = 'linux-quest'
        RETURNING match_id""", (member,))
    query(pb, """INSERT INTO game_match_players (match_id, member_id, cohort_id, player_status, score, duration_ms,
                                                 is_valid, finalized_at)
                 SELECT %s, %s, cohort_id, 'FINISHED', 9999, 1, TRUE, now() FROM member_enrollments
                 WHERE member_id = %s""", (match_id, member, member))
    body = records(member)
    assert body["summary"]["all"]["finished_count"] == 1 and body["summary"]["all"]["best_score"] == 120
    assert rankings(member)["me"]["total_score"] == 120


def test_score_policy_versions_are_not_mixed(pb, member):
    """G-17: 다른 정책 버전의 점수는 최고·누적·랭킹에서 빠지고, 횟수·시간·XP와 목록에는 버전과 함께 남는다."""
    play(pb, member, "pb-0001", "CLEARED", score=110)
    other_version = play(pb, member, "pb-0002", "CLEARED", score=149, elapsed_ms=3_000)
    run_script(pb, f"""ALTER TABLE python_block_runs DROP CONSTRAINT chk_python_block_runs_score_policy;
                       ALTER TABLE python_block_runs DISABLE TRIGGER trg_python_block_runs_guard_082;
                       UPDATE python_block_runs SET score_policy_version = 2 WHERE match_id = {other_version};
                       ALTER TABLE python_block_runs ENABLE TRIGGER trg_python_block_runs_guard_082""")
    body = records(member)
    ranked = body["summary"]["ranked"]
    assert (ranked["best_score"], ranked["total_score"]) == (110, 110)
    assert ranked["cleared_count"] == 2 and ranked["fastest_clear_ms"] == 3_000 and ranked["xp_awarded"] == 20
    assert {r["run_id"]: r["score_policy_version"] for r in body["runs"]["items"]}[other_version] == 2
    me = rankings(member)["me"]
    assert (me["total_score"], me["cleared_count"], me["best_score"]) == (110, 1, 110)


def test_real_api_play_flows_into_common_ranking_view(pb, member):
    """G-22·15: 실제 API로 플레이한 공식 점수가 공용 뷰(v_game_member_rankings)·랭킹·기록에 같은 값으로 반영된다."""
    api = Api(member)
    first = started(api)
    api.submit(first, wrong_order(pb, first))
    api.submit(first, answer_order(pb, first))
    second = started(api, "HARD")
    api.submit(second, answer_order(pb, second))
    retry = api.start("EASY", retry_of=first).json()["run"]["run_id"]
    api.submit(retry, answer_order(pb, retry))
    expected = run_row(pb, first)["score"] + run_row(pb, second)["score"]
    view = query(pb, """SELECT v.games_played, v.total_score, v.best_score FROM v_game_member_rankings v
                        JOIN games g USING (game_id) WHERE g.slug = 'python-block' AND v.member_id = %s""", (member,))
    me, body = rankings(member)["me"], records(member)
    assert len(view) == 1 and view[0]["games_played"] == me["cleared_count"] == 2
    assert view[0]["total_score"] == me["total_score"] == body["summary"]["ranked"]["total_score"] == expected
    assert view[0]["best_score"] == me["best_score"]
    assert body["summary"]["ranked"]["xp_awarded"] == total_xp(pb, member)
    item = body["runs"]["items"][0]
    assert item["run_id"] == retry and item["is_ranked"] is False
    assert api.get(f"/runs/{item['run_id']}/result").status_code == 200  # 상세는 기존 결과 API


def test_responses_do_not_expose_private_data(pb, member):
    """G-19: 응답 필드가 명세와 정확히 같고 회원 ID·Discord ID·블록 ID·정답이 없다."""
    rival = new_member(pb)
    query(pb, "UPDATE members SET discord_id = 'discord-secret-' || member_id WHERE member_id = ANY(%s)",
          ([member, rival],))
    run_id = play(pb, member, "pb-0001", "CLEARED")
    play(pb, rival, "pb-0001", "CLEARED")
    issue = issue_of(pb, run_id)
    api = Api(member)
    record, ranking = api.get("/me/records"), api.get("/rankings")
    assert set(record.json()["runs"]["items"][0]) == {
        "run_id", "problem_id", "difficulty", "is_ranked", "run_status", "attempts_used", "score", "duration_ms",
        "xp_status", "xp_awarded", "finished_at", "score_policy_version"}
    for item in [*ranking.json()["items"], ranking.json()["me"]]:
        assert set(item) == {"rank", "nickname", "total_score", "cleared_count", "best_score", "is_me"}
    for response in (record, ranking):
        assert response.headers["cache-control"] == "no-store"
        for secret in ("discord", "member_id", "snapshot", "solution", issue.problem.title, *issue.public_ids()):
            assert secret not in response.text
