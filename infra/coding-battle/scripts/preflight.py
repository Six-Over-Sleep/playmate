import json
import re

from pathlib import Path


ROOT = Path(__file__).resolve().parents[3]
INFRA = ROOT / "infra/coding-battle"


def require(condition, label):
    if not condition:
        raise RuntimeError(f"FAIL: {label}")

    print(f"PASS: {label}")


def read(relative):
    return (INFRA / relative).read_text(
        encoding="utf-8-sig"
    )


def read_env(relative):
    values = {}

    for line in read(relative).splitlines():
        line = line.strip()

        if not line or line.startswith("#"):
            continue

        key, value = line.split("=", 1)

        if key in values:
            raise RuntimeError(f"Duplicate setting: {key}")

        values[key] = value

    return values


def verify_redis():
    config = read("redis/redis.conf")

    for setting in (
        "bind 127.0.0.1",
        "port 6380",
        "protected-mode yes",
        "maxmemory 128mb",
        "maxmemory-policy noeviction",
        "maxclients 64",
        "appendonly no",
    ):
        require(
            setting in config.splitlines(),
            f"REDIS {setting}",
        )

    acl = read("redis/users.acl.example")

    require(
        "user default reset off" in acl.splitlines(),
        "REDIS DEFAULT USER DISABLED",
    )

    require(
        "~playmate:battle:*" in acl
        and "&playmate:battle:*" in acl,
        "REDIS KEY AND CHANNEL RESTRICTIONS",
    )

    require(
        "#REPLACE_WITH_SHA256" in acl,
        "REDIS CREDENTIAL PLACEHOLDER",
    )

    require(
        not re.search(
            r"\+(?:@all|config|flushdb|flushall|shutdown|acl)(?:\s|$)",
            acl,
            re.IGNORECASE,
        ),
        "REDIS ADMIN COMMANDS NOT GRANTED",
    )


def verify_proxy():
    config = read("nginx/websocket.conf")

    for setting in (
        "location = /ws/coding-battle",
        "proxy_http_version 1.1;",
        "proxy_set_header Upgrade $http_upgrade;",
        'proxy_set_header Connection "upgrade";',
        "proxy_set_header Cookie $http_cookie;",
        "proxy_set_header Origin $http_origin;",
        "proxy_cache off;",
        "proxy_buffering off;",
    ):
        require(setting in config, f"NGINX {setting}")

    require(
        "playmate-origin-guard.conf" in config
        and "local-test-only" not in config,
        "PRODUCTION ORIGIN GUARD REQUIRED",
    )

    behavior = json.loads(
        read("cloudfront/websocket-behavior.json")
    )

    require(
        behavior["path_pattern"] == "/ws/coding-battle",
        "CLOUDFRONT WEBSOCKET ROUTE",
    )

    require(
        behavior["cache_policy"] == "CachingDisabled",
        "CLOUDFRONT CACHING DISABLED",
    )

    require(
        behavior["origin_protocol_policy"] == "https-only",
        "CLOUDFRONT ORIGIN HTTPS REQUIRED",
    )

    require(
        behavior["production_enabled"] is False,
        "CLOUDFRONT PRODUCTION DISABLED",
    )


def verify_environment():
    backend = read_env("config/backend.env.example")
    frontend = read_env("config/frontend.env.example")

    require(
        backend["APP_ENV"] == "production",
        "PRODUCTION ENVIRONMENT",
    )

    require(
        backend["PLAYMATE_BATTLE_ENABLED"] == "0",
        "BACKEND FEATURE DISABLED",
    )

    require(
        backend["PLAYMATE_BATTLE_REDIS_URL"] == "",
        "NO STORED REDIS CREDENTIAL",
    )

    require(
        backend["PLAYMATE_SCHEMA_CHECK"] == "strict",
        "STRICT SCHEMA POLICY",
    )

    require(
        frontend["VITE_CODING_BATTLE_LIVE"] == "0",
        "FRONTEND FEATURE DISABLED",
    )

    require(
        frontend["VITE_CODING_BATTLE_RUNNER_ORIGIN"] == "",
        "RUNNER ORIGIN NOT PROVISIONED",
    )


def main():
    verify_redis()
    verify_proxy()
    verify_environment()

    print("=" * 55)
    print("CODING BATTLE DEPLOYMENT PREFLIGHT: PASS")
    print("AWS changes: 0")
    print("=" * 55)


if __name__ == "__main__":
    main()
