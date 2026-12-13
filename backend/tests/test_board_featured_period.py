"""명예의 전당 기간(반기) 필터 검증. 공유 DB에는 접근하지 않는다."""

from datetime import datetime

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from app.core import auth
from app.repositories import board_repository as repository
from app.routers import board as routes
from app.services import board_service as service


class RecordingCursor:
    """실행한 SQL·파라미터를 기록하고, DB 세션 시간대를 흉내 낸다."""

    def __init__(self, timezone_name="Etc/UTC"):
        self.queries = []
        self.connection = self
        self._timezone_name = timezone_name

    def get_parameter_status(self, name):
        return self._timezone_name if name == "TimeZone" else None

    def execute(self, sql, params=None):
        self.queries.append((" ".join(sql.split()), params))

    def fetchall(self):
        return []


# ---------- 반기 경계 ----------

def test_half_year_range_follows_korean_calendar_on_utc_db():
    # 7월 1일 0시(KST)는 UTC로 6월 30일 15시다.
    start, end = repository._half_year_range(RecordingCursor("Etc/UTC"), "2026-H2")
    assert (start, end) == (datetime(2026, 6, 30, 15), datetime(2026, 12, 31, 15))
    start, end = repository._half_year_range(RecordingCursor("Etc/UTC"), "2026-H1")
    assert (start, end) == (datetime(2025, 12, 31, 15), datetime(2026, 6, 30, 15))


def test_half_year_range_on_kst_db_uses_calendar_boundaries():
    start, end = repository._half_year_range(RecordingCursor("Asia/Seoul"), "2026-H2")
    assert (start, end) == (datetime(2026, 7, 1), datetime(2027, 1, 1))


def test_featured_repository_adds_period_before_limit():
    cursor = RecordingCursor("Asia/Seoul")
    assert repository.list_featured_posts(
        cursor, "hall-of-fame", "", 10, allowed_board_ids=[2], period="2026-H2"
    ) == []
    sql, params = cursor.queries[0]
    assert "AND p.created_at >= %s AND p.created_at < %s" in sql
    assert sql.index("AND p.created_at >= %s") < sql.index("LIMIT %s")
    assert params == [10, 10, [2], datetime(2026, 7, 1), datetime(2027, 1, 1), 100]


def test_featured_repository_without_period_has_no_date_filter():
    cursor = RecordingCursor()
    repository.list_featured_posts(cursor, "hall-of-fame", "", 10, allowed_board_ids=[2])
    sql, _params = cursor.queries[0]
    assert "p.created_at >=" not in sql


# ---------- 라우터 입력 검증 ----------

@pytest.fixture
def client(monkeypatch):
    app = FastAPI()
    app.include_router(routes.router)
    app.dependency_overrides[auth.get_current_member_id] = lambda: 1
    seen = {}

    def fake_list(kind, q, member_id, *, period=None, **_kwargs):
        seen["period"] = period
        return []

    monkeypatch.setattr(service, "list_featured_posts", fake_list)
    return TestClient(app), f"{routes.router.prefix}/boards/featured/hall-of-fame/posts", seen


@pytest.mark.parametrize("period", ["2026-H1", "2026-H2", "2027-H1", "2099-H2"])
def test_valid_period_is_passed_to_service(client, period):
    http, path, seen = client
    assert http.get(path, params={"period": period}).status_code == 200
    assert seen["period"] == period


@pytest.mark.parametrize("period", ["0000-H1", "9999-H2", "1999-H2", "2100-H1", "2026-H3", "2026", "abc", "2026-h2"])
def test_invalid_period_returns_422_instead_of_500(client, period):
    http, path, _seen = client
    assert http.get(path, params={"period": period}).status_code == 422


def test_period_is_optional(client):
    http, path, seen = client
    assert http.get(path).status_code == 200
    assert seen["period"] is None
