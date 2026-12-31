from urllib.parse import parse_qs, urlparse

from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.middleware.sessions import SessionMiddleware

from app.routers.auth import router, OAUTH_COOKIE_NAME


def create_client():
    app = FastAPI()

    app.add_middleware(
        SessionMiddleware,
        secret_key="test-session-secret",
        session_cookie="playmate_session",
    )

    app.include_router(router)

    return TestClient(
        app,
        base_url="https://testserver",
        follow_redirects=False,
    )


def start_login(client):
    response = client.get("/auth/discord/login")

    assert response.status_code == 302
    assert response.headers["cache-control"] == "no-store"
    assert OAUTH_COOKIE_NAME in client.cookies

    return parse_qs(
        urlparse(response.headers["location"]).query
    )["state"][0]


def test_oauth_state_independent_of_login_session():
    with create_client() as client:
        state = start_login(client)

        # 일반 로그인 세션이 변경되어도 OAuth State는 유지됩니다.
        client.cookies.set("playmate_session", "invalid-session")

        response = client.get(
            "/auth/discord/callback",
            params={"state": state},
        )

        assert response.status_code == 400
        assert response.json()["detail"] == (
            "Discord 인증 코드가 없습니다."
        )


def test_missing_oauth_cookie_is_rejected():
    with create_client() as client:
        response = client.get(
            "/auth/discord/callback",
            params={"state": "invalid"},
        )

        assert response.status_code == 400
        assert response.json()["detail"] == (
            "유효하지 않은 OAuth 인증 요청입니다."
        )


def test_mismatched_oauth_state_is_rejected():
    with create_client() as client:
        start_login(client)

        response = client.get(
            "/auth/discord/callback",
            params={"state": "invalid"},
        )

        assert response.status_code == 400
        assert response.json()["detail"] == (
            "유효하지 않은 OAuth 인증 요청입니다."
        )


def test_oauth_cookie_consumed_after_valid_state():
    with create_client() as client:
        state = start_login(client)

        client.get(
            "/auth/discord/callback",
            params={"state": state},
        )

        assert OAUTH_COOKIE_NAME not in client.cookies