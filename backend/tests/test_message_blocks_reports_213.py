"""익명 쪽지 차단·공통 신고 API(#213 추가 개발)의 인증·입력 검증·응답 형식·경로 테스트. DB에 접속하지 않는다.

DB를 포함한 권한·차단·중복 신고·동시성·관리자 검토는
tests/integration/test_postgres_message_blocks_reports.py(로컬 테스트 DB 필요)에 있다.
"""
import asyncio
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import get_args

import httpx
import pytest
from pydantic import ValidationError

from app.core.auth import get_current_member_id
from app.core.report_policy import DETAIL_MAX_LENGTH, REASON_CODES
from app.main import app
from app.routers.board_moderation import ReportCreate as PostReportCreate
from app.schemas.report import ReasonCode, ReportCreate
from app.services import admin_service, message_service, report_service

NOW = datetime.now(timezone.utc)
FORBIDDEN_KEYS = {
    "sender_member_id", "receiver_member_id", "member_id", "author_id", "author_member_id",
    "blocker_member_id", "blocked_member_id", "reporter_member_id", "reported_member_id",
    "nickname", "email", "discord_id", "profile_image_url", "report_count",
}
SHARED = Path(__file__).resolve().parents[2] / "shared"


def call(method, url, **kwargs):
    async def send():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            return await client.request(method, url, **kwargs)

    return asyncio.run(send())


def walk_keys(value):
    if isinstance(value, dict):
        for key, item in value.items():
            yield key
            yield from walk_keys(item)
    elif isinstance(value, list):
        for item in value:
            yield from walk_keys(item)


def report_payload(**overrides):
    data = {"target_type": "COMMENT", "target_id": 1, "reason_code": "SPAM", "detail": "광고입니다"}
    data.update(overrides)
    return data


@pytest.fixture
def logged_in():
    app.dependency_overrides[get_current_member_id] = lambda: 7
    yield 7
    app.dependency_overrides.clear()


# ---------------------------------------------------------------- 비로그인 접근 제한
@pytest.mark.parametrize("method,url", [
    ("POST", "/api/messages/conversations/1/block"),
    ("DELETE", "/api/messages/conversations/1/block"),
    ("GET", "/api/messages/blocks"),
    ("POST", "/api/reports"),
    ("GET", "/api/admin/content-reports"),
    ("GET", "/api/admin/content-reports/1"),
    ("PATCH", "/api/admin/content-reports/1"),
])
def test_block_and_report_apis_require_login(method, url, monkeypatch):
    for owner, names in ((message_service, ("block_conversation", "list_blocks", "unblock_conversation")),
                         (report_service, ("submit", "admin_list", "admin_detail", "admin_update_status")),
                         (admin_service, ("assert_admin",))):
        for name in names:
            monkeypatch.setattr(owner, name, lambda *a, **k: pytest.fail("인증 전에 서비스 호출"))
    app.dependency_overrides.clear()
    body = report_payload() if url == "/api/reports" else ({"status": "RESOLVED"} if method == "PATCH" else None)
    assert call(method, url, json=body).status_code == 401


# ---------------------------------------------------------------- 정책·입력 검증
def test_reason_codes_match_shared_policy_and_db_check():
    policy = json.loads((SHARED / "reportPolicy.json").read_text(encoding="utf-8"))
    codes = [item["code"] for item in policy["reasons"]]
    assert codes == list(REASON_CODES) == list(get_args(ReasonCode))
    assert len(codes) == 6 and DETAIL_MAX_LENGTH == 500
    # 기존 게시글 신고 API도 같은 사유를 받는다(HATE는 기존 데이터 호환용으로 유지).
    post_reasons = set(get_args(PostReportCreate.model_fields["reason"].annotation))
    assert set(codes) <= post_reasons and "HATE" in post_reasons
    migration = (Path(__file__).resolve().parents[2] / "database" / "sql" / "073_message_blocks_reports.sql")
    sql = migration.read_text(encoding="utf-8")
    for code in codes:
        assert f"'{code}'" in sql


@pytest.mark.parametrize("field", ["reporter_member_id", "reported_member_id", "member_id", "author_member_id"])
def test_report_rejects_client_supplied_member_ids(field):
    with pytest.raises(ValidationError):
        ReportCreate(**report_payload(**{field: 1}))


@pytest.mark.parametrize("overrides", [
    {"reason_code": ""},
    {"reason_code": "HATE"},          # 화면에서 제공하지 않는 사유
    {"reason_code": "spam"},
    {"target_type": "MEMBER"},
    {"target_id": 0},
    {"detail": "가" * (DETAIL_MAX_LENGTH + 1)},
])
def test_invalid_report_payload_is_rejected(overrides):
    with pytest.raises(ValidationError):
        ReportCreate(**report_payload(**overrides))


def test_report_detail_is_optional_and_trimmed():
    assert ReportCreate(**report_payload(detail=None)).detail is None
    assert ReportCreate(**report_payload(detail="  상세  ")).detail == "상세"
    assert ReportCreate(**report_payload(detail="가" * DETAIL_MAX_LENGTH)).detail == "가" * DETAIL_MAX_LENGTH


def test_invalid_report_returns_422_without_service(logged_in, monkeypatch):
    monkeypatch.setattr(report_service, "submit", lambda *a, **k: pytest.fail("검증 전에 서비스 호출"))
    response = call("POST", "/api/reports", json=report_payload(reported_member_id=99))
    assert response.status_code == 422


# ---------------------------------------------------------------- 응답 형식·경로
def test_blocks_path_is_not_captured_by_conversation_routes(logged_in, monkeypatch):
    """정적 경로 /blocks는 대화방 경로와 겹치지 않는다."""
    monkeypatch.setattr(message_service, "list_blocks", lambda member_id: {"items": []})
    response = call("GET", "/api/messages/blocks")
    assert response.status_code == 200
    assert response.json() == {"items": []}


def test_block_response_hides_identity_and_new_vs_existing(logged_in, monkeypatch):
    seen = {}

    def fake_block(member_id, conversation_id):
        seen.update(member=member_id, conversation=conversation_id)
        return {"blocked": True, "blocked_member_id": 5, "counterpart_member_id": 5, "created": True}

    monkeypatch.setattr(message_service, "block_conversation", fake_block)
    response = call("POST", "/api/messages/conversations/12/block")
    assert response.status_code == 200
    assert response.json() == {"blocked": True}
    assert seen == {"member": 7, "conversation": 12}


def test_block_list_response_hides_identity(logged_in, monkeypatch):
    monkeypatch.setattr(message_service, "list_blocks", lambda member_id: {"items": [{
        "conversation_id": 3, "created_at": NOW, "source_type": "POST", "source_title": "글",
        "blocked_member_id": 5, "nickname": "실명", "discord_id": "x",
    }]})
    data = call("GET", "/api/messages/blocks").json()
    assert set(data["items"][0]) == {"conversation_id", "created_at", "source_type", "source_title"}
    assert not FORBIDDEN_KEYS & set(walk_keys(data))


def test_unblock_returns_204_for_own_block(logged_in, monkeypatch):
    seen = {}
    monkeypatch.setattr(message_service, "unblock_conversation",
                        lambda member_id, conversation_id: seen.update(m=member_id, c=conversation_id))
    response = call("DELETE", "/api/messages/conversations/9/block")
    assert response.status_code == 204 and response.content == b""
    assert seen == {"m": 7, "c": 9}


@pytest.mark.parametrize("url", ["/api/messages/conversations/0/block", "/api/messages/conversations/abc/block"])
@pytest.mark.parametrize("method", ["POST", "DELETE"])
def test_block_ids_are_validated(logged_in, url, method):
    assert call(method, url).status_code == 422


def test_report_response_contains_only_receipt(logged_in, monkeypatch):
    def fake_submit(member_id, target_type, target_id, reason, detail):
        assert (member_id, target_type, target_id, reason, detail) == (7, "MESSAGE", 4, "ABUSE", None)
        return {"status": "RECEIVED", "hidden": False, "report_id": 1, "reported_member_id": 5, "report_count": 2}

    monkeypatch.setattr(report_service, "submit", fake_submit)
    response = call("POST", "/api/reports", json=report_payload(target_type="MESSAGE", target_id=4,
                                                                 reason_code="ABUSE", detail="  "))
    assert response.status_code == 201
    assert response.json() == {"status": "RECEIVED", "hidden": False}


def test_admin_apis_check_admin_before_service(logged_in, monkeypatch):
    from fastapi import HTTPException

    def deny(member_id):
        raise HTTPException(status_code=403, detail="관리자 권한이 없습니다.")

    monkeypatch.setattr(admin_service, "assert_admin", deny)
    for name in ("admin_list", "admin_detail", "admin_update_status"):
        monkeypatch.setattr(report_service, name, lambda *a, **k: pytest.fail("권한 확인 전에 서비스 호출"))
    assert call("GET", "/api/admin/content-reports").status_code == 403
    assert call("GET", "/api/admin/content-reports/1").status_code == 403
    assert call("PATCH", "/api/admin/content-reports/1", json={"status": "RESOLVED"}).status_code == 403


def test_admin_status_update_accepts_only_known_status(logged_in, monkeypatch):
    monkeypatch.setattr(admin_service, "assert_admin", lambda member_id: None)
    monkeypatch.setattr(report_service, "admin_update_status", lambda *a: pytest.fail("검증 전에 서비스 호출"))
    response = call("PATCH", "/api/admin/content-reports/1", json={"status": "DELETED"})
    assert response.status_code == 422
