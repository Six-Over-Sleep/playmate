import argparse
import base64
import hashlib
import http.client
import secrets

from http.server import (
    BaseHTTPRequestHandler,
    ThreadingHTTPServer,
)


PATH = "/api/ws/coding-battle"

TEST_ORIGIN = "https://playmate.example.invalid"
TEST_COOKIE = "session=local-test-session"

GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


def websocket_accept(key):
    return base64.b64encode(
        hashlib.sha1(
            (key + GUID).encode("ascii")
        ).digest()
    ).decode("ascii")


class TestUpstream(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def reject(self, status):
        self.send_response(status)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self):
        if self.path != PATH:
            self.reject(404)
            return

        if self.headers.get("Cookie") != TEST_COOKIE:
            self.reject(401)
            return

        if self.headers.get("Origin") != TEST_ORIGIN:
            self.reject(403)
            return

        if (
            self.headers.get("Upgrade", "").lower()
            != "websocket"
            or self.headers.get("Connection", "").lower()
            != "upgrade"
            or self.headers.get("Sec-WebSocket-Version")
            != "13"
            or self.headers.get("X-Forwarded-Proto")
            != "https"
        ):
            self.reject(400)
            return

        key = self.headers.get("Sec-WebSocket-Key")

        if not key:
            self.reject(400)
            return

        self.send_response(101)
        self.send_header("Upgrade", "websocket")
        self.send_header("Connection", "Upgrade")

        self.send_header(
            "Sec-WebSocket-Accept",
            websocket_accept(key),
        )

        self.end_headers()
        self.close_connection = True


def request(port, *, method="GET", path=PATH, changes=None):
    key = base64.b64encode(
        secrets.token_bytes(16)
    ).decode("ascii")

    headers = {
        "Upgrade": "websocket",
        "Connection": "Upgrade",
        "Sec-WebSocket-Key": key,
        "Sec-WebSocket-Version": "13",
        "Origin": TEST_ORIGIN,
        "Cookie": TEST_COOKIE,
        "X-Test-Origin": "local-test-only",
    }

    for name, value in (changes or {}).items():
        if value is None:
            headers.pop(name, None)
        else:
            headers[name] = value

    connection = http.client.HTTPConnection(
        "127.0.0.1",
        port,
        timeout=5,
    )

    try:
        connection.request(
            method,
            path,
            headers=headers,
        )

        response = connection.getresponse()

        if response.status == 101:
            assert response.getheader(
                "Sec-WebSocket-Accept"
            ) == websocket_accept(key)

        return response.status

    finally:
        connection.close()


def verify(port):
    cases = [
        (
            "WEBSOCKET UPGRADE AND SESSION FORWARDING",
            {},
            101,
        ),
        (
            "ORIGIN GUARD BLOCKS DIRECT ACCESS",
            {"changes": {"X-Test-Origin": None}},
            403,
        ),
        (
            "INVALID ORIGIN BLOCKED",
            {"changes": {"Origin": "https://invalid.example"}},
            403,
        ),
        (
            "MISSING SESSION BLOCKED",
            {"changes": {"Cookie": None}},
            401,
        ),
        (
            "NON WEBSOCKET REQUEST BLOCKED",
            {"changes": {"Upgrade": None}},
            426,
        ),
        (
            "POST REQUEST BLOCKED",
            {"method": "POST"},
            405,
        ),
        (
            "UNREGISTERED ROUTE BLOCKED",
            {"path": "/ws/unknown"},
            404,
        ),
    ]

    for label, options, expected in cases:
        actual = request(port, **options)

        assert actual == expected, (
            f"{label}: expected={expected}, actual={actual}"
        )

        print(f"PASS: {label}")

    print("WEBSOCKET PROXY VERIFICATION: PASS")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()

    parser.add_argument(
        "--upstream",
        action="store_true",
    )

    parser.add_argument(
        "--port",
        type=int,
    )

    args = parser.parse_args()

    if args.upstream:
        ThreadingHTTPServer(
            ("127.0.0.1", 8000),
            TestUpstream,
        ).serve_forever()

    elif args.port and 1 <= args.port <= 65535:
        verify(args.port)

    else:
        parser.error("--port or --upstream required")
