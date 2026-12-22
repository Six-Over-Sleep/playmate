"""Code Shuffle(python-block) API 단위 테스트(DB 없이).

라우터·스키마·오류 변환·캐시 금지 헤더·응답 화이트리스트·모듈 중복 로딩·기동 검사 불변·XP 복구 가능 오류 범위·
트랜잭션 오류 처리(커밋 후 오류 응답, 커밋 결과 불명 전파)·요청 제한·준비 상태 캐시를 확인한다.
실제 DB 동작(동시성·XP·마감)은 integration/test_postgres_python_block_api.py에서 확인한다.
"""
from __future__ import annotations

import sys
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

import psycopg2
import psycopg2.errors as pg_errors
import pytest
from fastapi import HTTPException

from app.core.db_connect import CommitOutcomeUnknownError
from app.main import app
from app.services import python_block_readiness as readiness
from app.services import python_block_records_service as records_service
from app.services import python_block_service as service
from app.services import python_block_xp_service as xp

BASE = "/api/gamezone/python-block"
BACKEND = Path(__file__).resolve().parents[1]
NOW = datetime(2026, 12, 21, 3, 0, tzinfo=timezone.utc)


def run_view(**overrides) -> dict:
    view = {
        "run_id": 10, "difficulty": "EASY", "is_ranked": True, "run_status": "RUNNING", "attempts_used": 0,
        "max_attempts": 3, "remaining_attempts": 3, "time_limit_ms": 60000, "started_at": NOW, "deadline_at": NOW,
        "server_now": NOW, "remaining_ms": 1000, "finished_at": None, "score": None, "xp_status": None,
        "xp_awarded": 0,
        "problem": {"problem_id": "pb-0001", "difficulty": "EASY", "topic": "variables", "title": "t",
                    "description": "d", "blocks": [{"id": "A" * 12, "indent": 0, "code": "x = 1"}]},
    }
    view.update(overrides)
    return view


@pytest.fixture(autouse=True)
def _reset():
    service.LIMITER.reset()
    readiness.clear_cache()
    yield
    service.LIMITER.reset()
    readiness.clear_cache()


# ---------------------------------------------------------------- 라우터·스키마

def test_routes_registered_with_prefix(client, monkeypatch):
    from app.routers.python_block import router

    paths = {route.path for route in router.routes}
    for path in ("/config", "/runs", "/runs/current", "/runs/{run_id}", "/runs/{run_id}/submissions",
                 "/runs/{run_id}/abandon", "/runs/{run_id}/result", "/me/records", "/rankings"):
        assert BASE + path in paths
    monkeypatch.setattr(service, "current_run", lambda member_id: {"run": None, "expired_run_id": None})
    assert client.get(BASE + "/runs/current").json() == {"run": None, "expired_run_id": None}  # 앱에 등록됨


def test_unauthenticated_requests_are_rejected_without_db(client):
    """O-1: 인증 의존성이 서비스·DB보다 먼저 실행된다."""
    app.dependency_overrides.clear()
    for method, path in (("GET", "/config"), ("POST", "/runs"), ("GET", "/runs/1"),
                         ("POST", "/runs/1/submissions"), ("GET", "/runs/1/result"),
                         ("GET", "/me/records"), ("GET", "/rankings")):
        assert client.request(method, BASE + path, json={}).status_code == 401


def test_request_schema_rejects_client_controlled_fields(client, monkeypatch):
    """회원·점수·XP·공식 여부·스냅샷 등 서버 결정 값은 받지 않는다(422). 크기 제한도 확인."""
    called = []
    monkeypatch.setattr(service, "start_run", lambda *a: called.append(a) or (True, run_view()))
    monkeypatch.setattr(service, "submit", lambda *a: called.append(a))
    for body in ({"difficulty": "EASY", "member_id": 2}, {"difficulty": "EASY", "is_ranked": False},
                 {"difficulty": "EASY", "problem_id": "pb-0001"}, {"difficulty": "easy"}, {},
                 {"difficulty": "EASY", "retry_of": 0}, {"difficulty": "EASY", "retry_of": 2 ** 63}):
        assert client.post(BASE + "/runs", json=body).status_code == 422, body
    good = "00000000-0000-4000-8000-000000000000"
    for body in ({"request_id": good, "order": ["A" * 12], "score": 150},
                 {"request_id": good, "order": ["A" * 12], "snapshot": {}},
                 {"request_id": "not-a-uuid", "order": ["A" * 12]}, {"request_id": good, "order": []},
                 {"request_id": good, "order": ["A" * 12] * 16}, {"request_id": good, "order": ["A" * 33]},
                 {"request_id": good, "order": [1]}, {"request_id": good}):
        assert client.post(BASE + "/runs/1/submissions", json=body).status_code == 422, body
    assert client.get(BASE + "/runs/0").status_code == 422
    assert client.get(BASE + f"/runs/{2 ** 63}").status_code == 422
    assert called == []


def test_start_status_codes_and_no_store(client, monkeypatch):
    monkeypatch.setattr(service, "start_run", lambda member_id, difficulty, retry_of: (True, run_view()))
    response = client.post(BASE + "/runs", json={"difficulty": "EASY"})
    assert response.status_code == 201 and response.headers["cache-control"] == "no-store"
    monkeypatch.setattr(service, "start_run", lambda member_id, difficulty, retry_of: (False, run_view()))
    response = client.post(BASE + "/runs", json={"difficulty": "EASY"})
    assert response.status_code == 200 and response.json()["created"] is False


def test_domain_errors_become_json_with_no_store(client, monkeypatch):
    def fail(member_id, run_id):
        raise service.PythonBlockError(404, "RUN_NOT_FOUND", "경기를 찾을 수 없습니다.")

    monkeypatch.setattr(service, "get_run", fail)
    response = client.get(BASE + "/runs/5")
    assert response.status_code == 404
    assert response.json() == {"detail": "경기를 찾을 수 없습니다.", "code": "RUN_NOT_FOUND"}
    assert response.headers["cache-control"] == "no-store"


def test_response_models_whitelist_fields(client, monkeypatch):
    """O-17: 서비스가 실수로 내부 값을 넣어도 응답 모델이 걸러 낸다."""
    leaked = run_view(snapshot={"problem": {}}, solution="print(1)", problem_hash="x" * 64)
    leaked["problem"] = {**leaked["problem"], "answers": [["a"]], "explanation": "e"}
    leaked["problem"]["blocks"][0]["key"] = "a"
    monkeypatch.setattr(service, "get_run", lambda member_id, run_id: leaked)
    body = client.get(BASE + "/runs/10").json()
    text = str(body)
    for word in ("snapshot", "solution", "problem_hash", "answers", "explanation", "'key'"):
        assert word not in text
    assert body["problem"]["blocks"] == [{"id": "A" * 12, "indent": 0, "code": "x = 1"}]


def test_config_reports_readiness(client, monkeypatch):
    state = readiness.Readiness(core_ready=True, core_reason=None, can_start=False, start_reason="GAME_NOT_PUBLISHED",
                                game_status="DRAFT", xp_ready=False, xp_reason="XP_POLICY_MISSING",
                                xp_amounts={"EASY": 10}, daily_xp_limit=150,
                                problem_counts={"EASY": 10, "NORMAL": 10, "HARD": 10},
                                missing=("secret_table",))
    monkeypatch.setattr(readiness, "evaluate", lambda: state)
    response = client.get(BASE + "/config")
    body = response.json()
    assert response.status_code == 200 and body["can_start"] is False and body["reason"] == "GAME_NOT_PUBLISHED"
    assert body["xp_available"] is False and body["daily_xp_limit"] is None
    assert all(item["xp_amount"] is None for item in body["difficulties"])
    assert "secret_table" not in response.text and "DRAFT" not in response.text


def test_records_and_rankings_query_validation(client, monkeypatch):
    """기본값과 경계만 서비스에 도달하고 잘못된 필터·페이지 값은 422."""
    calls = []

    def stop(*args):
        calls.append(args)
        raise service.PythonBlockError(503, "SCHEMA_MISSING", "x")

    monkeypatch.setattr(records_service, "records", stop)
    monkeypatch.setattr(records_service, "rankings", stop)
    for query in ("difficulty=easy", "difficulty=", "mode=ALLL", "limit=0", "limit=51", "limit=x", "offset=-1",
                  f"offset={2 ** 63}"):
        assert client.get(f"{BASE}/me/records?{query}").status_code == 422, query
    assert client.get(f"{BASE}/rankings?difficulty=NONE").status_code == 422
    assert calls == []
    client.get(f"{BASE}/me/records")
    client.get(f"{BASE}/me/records?difficulty=HARD&mode=PRACTICE&limit=50&offset=7")
    response = client.get(f"{BASE}/rankings")
    assert calls == [(1, "ALL", "ALL", 20, 0), (1, "HARD", "PRACTICE", 50, 7), (1, "ALL")]
    assert response.headers["cache-control"] == "no-store"


def test_records_and_rankings_share_read_limit(monkeypatch):
    """새 조회 API도 기존 회원별 읽기 제한을 함께 쓴다(DB 접근 전에 429)."""
    monkeypatch.setitem(service.LIMITS, "read", (0, 60.0))
    for call in (records_service.records, records_service.rankings):
        with pytest.raises(service.PythonBlockError) as info:
            call(1)
        assert info.value.status == 429


@pytest.mark.parametrize("error, reason", [
    (pg_errors.UndefinedTable("x"), "XP_SCHEMA_MISSING"), (pg_errors.UndefinedColumn("x"), "XP_SCHEMA_MISSING"),
    (pg_errors.InsufficientPrivilege("x"), "XP_PERMISSION_DENIED"),
])
def test_xp_readiness_isolates_expected_errors(monkeypatch, error, reason):
    monkeypatch.setattr(readiness, "_read_xp", lambda cursor: (_ for _ in ()).throw(error))
    assert readiness._xp(None) == (reason, {}, None)
    assert reason in readiness.REASON_MESSAGES


@pytest.mark.parametrize("error", [
    pg_errors.DeadlockDetected("x"), pg_errors.SerializationFailure("x"), pg_errors.QueryCanceled("x"),
    psycopg2.OperationalError("x"), psycopg2.InterfaceError("x"), RuntimeError("x"), KeyError("bug"),
])
def test_xp_readiness_propagates_other_errors(monkeypatch, error):
    monkeypatch.setattr(readiness, "_read_xp", lambda cursor: (_ for _ in ()).throw(error))
    with pytest.raises(type(error)):
        readiness._xp(None)


# ---------------------------------------------------------------- 모듈 로딩·기동

def test_modules_are_loaded_once_under_app_prefix():
    """app. / backend.app. 혼용으로 같은 모듈(요청 제한·캐시 상태)이 두 번 로딩되지 않는다."""
    for name in ("services.python_block_records_service", "python_block", "python_block.bank", "python_block.grader", "services.python_block_service",
                 "services.python_block_xp_service", "services.python_block_readiness",
                 "repositories.python_block_repository", "routers.python_block", "schemas.python_block"):
        assert f"app.{name}" in sys.modules
        assert f"backend.app.{name}" not in sys.modules, name


def test_new_modules_use_single_import_prefix():
    files = ["app/routers/python_block.py", "app/schemas/python_block.py", "app/services/python_block_service.py",
             "app/services/python_block_readiness.py", "app/services/python_block_records_service.py",
             "app/repositories/python_block_repository.py"]
    for path in files:
        assert "backend.app" not in (BACKEND / path).read_text(encoding="utf-8"), path
    xp_text = (BACKEND / "app/services/python_block_xp_service.py").read_text(encoding="utf-8")
    # 공용 XP 모듈은 LINUX QUEST와 같은 경로로 재사용(이미 그 이름으로 로딩되는 모듈)
    assert "from backend.app.services.xp_service import" in xp_text


def test_startup_schema_check_is_unchanged():
    """O-3: 기동 strict 검사에 082를 넣지 않는다(082 없이도 기동). 준비 상태는 실행 시점에 따로 확인."""
    text = (BACKEND / "app/core/schema_check.py").read_text(encoding="utf-8")
    assert "python_block" not in text and "python-block" not in text


def test_main_registers_router_minimally():
    text = (BACKEND / "app/main.py").read_text(encoding="utf-8")
    assert text.count("python_block_router") == 2  # import 1줄 + include_router 1줄
    assert text.count("from app.routers.python_block import router as python_block_router") == 1


def test_db_failure_in_readiness_is_not_cached(monkeypatch):
    """DB 연결 실패를 '준비 안 됨'으로 바꾸거나 캐시하지 않고 그대로 전파(전역 처리기가 503)."""
    calls = []

    def broken():
        calls.append(1)
        raise RuntimeError("PostgreSQL 연결에 실패했습니다.")

    monkeypatch.setattr(readiness, "evaluate", broken)
    for _ in range(2):
        with pytest.raises(RuntimeError):
            readiness.current()
    assert len(calls) == 2


def test_readiness_cache_ttl(monkeypatch):
    calls = []
    monkeypatch.setattr(readiness, "evaluate", lambda: calls.append(1) or "state")
    clock = [1000.0]
    monkeypatch.setattr(readiness.time, "monotonic", lambda: clock[0])
    assert readiness.current() == "state" and readiness.current() == "state"
    clock[0] += readiness.CACHE_TTL + 1
    readiness.current()
    assert len(calls) == 2


# ---------------------------------------------------------------- 트랜잭션 처리

def _fake_db(monkeypatch, *, commit_error: Exception | None = None):
    events = []

    @contextmanager
    def fake_cursor(commit=False, read_only=False):
        events.append("begin")
        try:
            yield object()
        except BaseException:
            events.append("rollback")
            raise
        if commit_error is not None:
            events.append("commit-unknown")
            raise commit_error
        events.append("commit")

    monkeypatch.setattr(service, "db_cursor", fake_cursor)
    return events


def test_domain_error_is_raised_after_commit(monkeypatch):
    """마감 확정 같은 쓰기 뒤의 업무 오류는 커밋 후 응답한다(HTTP 오류로 롤백되지 않음)."""
    events = _fake_db(monkeypatch)

    def body(cursor):
        events.append("expire")
        raise service.PythonBlockError(409, "RUN_EXPIRED", "x")

    with pytest.raises(service.PythonBlockError):
        service._transaction(body)
    assert events == ["begin", "expire", "commit"]


def test_other_errors_roll_back(monkeypatch):
    events = _fake_db(monkeypatch)
    with pytest.raises(ValueError):
        service._transaction(lambda cursor: (_ for _ in ()).throw(ValueError("bug")))
    assert events == ["begin", "rollback"]


def test_commit_outcome_unknown_is_propagated(monkeypatch):
    """커밋 결과 불명은 롤백으로 간주해 오류 응답(재시도 유도)을 바꾸지 않고 그대로 전파한다."""
    _fake_db(monkeypatch, commit_error=CommitOutcomeUnknownError("DB 저장 결과를 확인하지 못했습니다."))
    with pytest.raises(CommitOutcomeUnknownError):
        service._transaction(lambda cursor: "ok")


def test_rate_limit():
    limit, _ = service.LIMITS["submit"]
    for _ in range(limit):
        service._limit("submit", 7)
    with pytest.raises(service.PythonBlockError) as info:
        service._limit("submit", 7)
    assert info.value.status == 429
    service._limit("submit", 8)  # 회원별로 따로 센다


# ---------------------------------------------------------------- XP 서비스

class FakeCursor:
    def __init__(self):
        self.statements = []

    def execute(self, sql, params=None):
        self.statements.append(sql.strip())


RUN = {"member_id": 1, "match_id": 99, "problem_id": "pb-0001", "difficulty": "EASY", "is_ranked": True,
       "run_status": "CLEARED"}


@pytest.mark.parametrize("error", [
    HTTPException(503, "XP 지급 정책이 없습니다"),
    pg_errors.UndefinedTable("missing"),
    pg_errors.UndefinedColumn("missing"),
    pg_errors.InsufficientPrivilege("denied"),
    pg_errors.CheckViolation("check"),
    pg_errors.NumericValueOutOfRange("range"),
])
def test_recoverable_xp_errors_become_unavailable(monkeypatch, error):
    """O-42: 복구 가능한 오류 범위 — SAVEPOINT로 되돌리고 UNAVAILABLE."""
    cursor = FakeCursor()
    monkeypatch.setattr(xp, "_award", lambda cursor, **kw: (_ for _ in ()).throw(error))
    result = xp.award(cursor, RUN, NOW)
    assert result == xp.XpResult("UNAVAILABLE", 0)
    assert cursor.statements == ["SAVEPOINT python_block_xp", "ROLLBACK TO SAVEPOINT python_block_xp",
                                 "RELEASE SAVEPOINT python_block_xp"]


@pytest.mark.parametrize("error", [
    pg_errors.DeadlockDetected("deadlock"),
    pg_errors.SerializationFailure("serialization"),
    pg_errors.LockNotAvailable("lock timeout"),
    pg_errors.QueryCanceled("statement timeout"),
    psycopg2.OperationalError("server closed the connection"),
    psycopg2.InterfaceError("connection already closed"),
    pg_errors.UniqueViolation("unexpected"),
    pg_errors.DivisionByZero("bug"),
    CommitOutcomeUnknownError("unknown"),
    ValueError("bug"),
])
def test_non_recoverable_xp_errors_propagate(monkeypatch, error):
    """O-43: 연결 종료·교착·직렬화 실패·시간 초과·알 수 없는 오류는 삼키지 않는다(트랜잭션 전체 롤백)."""
    cursor = FakeCursor()
    monkeypatch.setattr(xp, "_award", lambda cursor, **kw: (_ for _ in ()).throw(error))
    with pytest.raises(type(error)):
        xp.award(cursor, RUN, NOW)
    assert cursor.statements == ["SAVEPOINT python_block_xp"]


def test_finalize_marks_ineligible_without_awarding(monkeypatch):
    calls = []
    monkeypatch.setattr(xp, "award", lambda *a: calls.append("award"))
    for run in ({**RUN, "is_ranked": False}, {**RUN, "run_status": "FAILED"}, {**RUN, "run_status": "EXPIRED"},
                {**RUN, "run_status": "ABANDONED"}):
        saved = []
        result = xp.finalize(FakeCursor(), run, NOW, lambda c, mid, status, amount: saved.append((status, amount)))
        assert result.status == "INELIGIBLE" and saved == [("INELIGIBLE", 0)]
    assert calls == []


def test_xp_contract_helpers():
    assert xp.event_key("pb-0007") == "PYTHON_BLOCK:PROBLEM:pb-0007"
    assert str(xp.activity_date(datetime(2026, 12, 21, 14, 59, 59, tzinfo=timezone.utc))) == "2026-12-21"
    assert str(xp.activity_date(datetime(2026, 12, 21, 15, 0, 0, tzinfo=timezone.utc))) == "2026-12-22"
    with pytest.raises(ValueError):
        xp.activity_date(datetime(2026, 12, 21))
    assert xp.capped_award(10, 150, 145) == 5 and xp.capped_award(10, 150, 150) == 0
    assert xp.capped_award(10, 150, 200) == 0
