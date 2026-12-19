"""코딩 배틀 환경별 활성화 정책."""

DEVELOPMENT_ENVIRONMENTS = frozenset({
    "development",
    "test",
})


def is_battle_enabled(
    app_env: str,
    enabled: str | None,
) -> bool:
    # 운영 활성화는 별도 배포 승인 이후에 허용한다.
    return (
        app_env in DEVELOPMENT_ENVIRONMENTS
        and enabled == "1"
    )
