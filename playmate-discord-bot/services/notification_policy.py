"""댓글·대댓글 DM의 순수 규칙 (Issue #171에서 notification_service로부터 분리).

discord.py와 config를 import하지 않는다: Gateway Bot(services.notification_service)과 DM Lambda(dm_share)가 함께 쓴다.
기존 동작은 그대로다 (notification_service가 같은 이름으로 다시 내보낸다).

익명 쪽지 알림 (ANONYMOUS_MESSAGE, Issue #250)
  문구는 고정이다: 발신자 닉네임·ID, 쪽지 본문, 원문 게시글 제목은 넣지 않는다 (익명성).
  필요한 쪽지 상태는 공동 선점 SQL(repositories.dm_delivery_repository)이 anon_* 값으로 함께 읽는다. 그 값이 없는 행은
  보내지 않는다 (일반 댓글 알림처럼 통과시키지 않는다). 기존 COMMENT/REPLY/REACTION의 판정 순서와 결과는 그대로다.
"""
from typing import Any, Mapping


def dm_allowed(opt_in: bool | None) -> bool:
    """기본 ON: 사용자가 직접 끈 false만 미허용이다. true와 NULL(아직 선택하지 않음)은 허용한다."""
    return opt_in is not False


ANONYMOUS_MESSAGE = "ANONYMOUS_MESSAGE"

DM_MESSAGES = {
    "COMMENT": "💬 내 게시글에 새 댓글이 달렸어요.",   # 받는 사람: 게시글 작성자
    "REPLY": "↪️ 내 댓글에 새 답글이 달렸어요.",       # 받는 사람: 부모 댓글 작성자
    ANONYMOUS_MESSAGE: "📩 새로운 익명 쪽지가 도착했습니다.",   # 받는 사람: 쪽지 수신자 (#250)
}


LINK_LABEL = "🔗 PlayMate에서 보기"
# 익명 쪽지 DM의 고정 안내 문구와 링크 이름. 발신자·쪽지에서 온 값을 조합하지 않는다.
ANONYMOUS_MESSAGE_BODY = "PlayMate에서 쪽지를 확인해 주세요."
ANONYMOUS_MESSAGE_LINK_LABEL = "🔗 쪽지 확인하기"
# 프론트 대화방 경로 /messages/{conversation_id}가 받는 ID 자릿수 (frontend/src/utils/messages.js: \d{1,15})
CONVERSATION_ID_MAX = 10 ** 15 - 1


def conversation_id_of(value) -> int | None:
    """대화방 링크에 쓸 수 있는 conversation_id. 양의 정수이고 프론트 경로가 받는 15자리 이하일 때만, 아니면 None."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        number = value
    elif isinstance(value, str) and value.strip().isascii() and value.strip().isdigit():
        number = int(value.strip())
    else:
        return None
    return number if 0 < number <= CONVERSATION_ID_MAX else None


def build_dm_message(notification: Mapping[str, Any], url: str | None = None) -> str | None:
    """알림 종류에 맞는 DM 문구. 아직 지원하지 않는 종류(REACTION 등)면 None (SKIPPED 처리).

    url이 있으면 마지막 줄에 원본 게시글 링크를 붙인다. 제목과 문구, 보낼 대상은 링크와 무관하게 같다.
    """
    message = DM_MESSAGES.get(notification["notification_type"])
    if message is None:
        return None
    if notification["notification_type"] == ANONYMOUS_MESSAGE:
        # 고정 문구만: 게시글 제목 등 알림 행의 다른 값은 쓰지 않는다. 링크는 대화방 주소다.
        text = f"{message}\n{ANONYMOUS_MESSAGE_BODY}"
        return f"{text}\n{ANONYMOUS_MESSAGE_LINK_LABEL}: {url}" if url else text
    title = (notification.get("post_title") or "").strip()
    text = f"{message}\n게시글: {title}" if title else message
    return f"{text}\n{LINK_LABEL}: {url}" if url else text


def to_discord_id(value) -> int | None:
    """members.discord_id(varchar)를 Discord 사용자 ID로. 숫자가 아니면(탈퇴 시 'w<member_id>') None."""
    try:
        number = int(str(value).strip())
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


def skip_reason(notification: Mapping[str, Any]) -> str | None:
    """DM을 보내지 않아야 하는 이유. 보내야 하면 None."""
    if notification["actor_member_id"] == notification["receiver_member_id"]:
        return "본인 알림"
    if notification.get("target_missing"):
        return "대상 없음"
    if not dm_allowed(notification.get("receiver_dm_opt_in")):
        return "DM 알림 꺼짐"
    if to_discord_id(notification.get("receiver_discord_id")) is None:
        return "Discord 계정 없음"
    if build_dm_message(notification) is None:
        return f"지원하지 않는 알림 종류: {notification['notification_type']}"
    if notification["notification_type"] == ANONYMOUS_MESSAGE:
        return anonymous_message_skip_reason(notification)
    return None


# 공동 선점 SQL이 익명 쪽지 행에 붙이는 확인 값. 하나라도 없으면 상태를 확인하지 못한 것이다.
ANONYMOUS_FIELDS = ("anon_message_found", "anon_refs_match", "anon_conversation_id", "anon_hidden", "anon_read",
                    "anon_sender_active", "anon_receiver_active", "anon_blocked")


def anonymous_message_skip_reason(notification: Mapping[str, Any]) -> str | None:
    """익명 쪽지 알림만의 발송 제외 이유 (선점 시점의 최신 쪽지·회원·차단 상태). 보내야 하면 None.

    사유 문구는 notifications.error_message에 남는다: 발신자 정보나 쪽지 내용을 넣지 않는다.
    """
    if any(name not in notification for name in ANONYMOUS_FIELDS):
        return "쪽지 확인 정보 없음"
    if notification["anon_message_found"] is not True:
        return "쪽지 없음"
    if notification["anon_refs_match"] is not True or conversation_id_of(notification["anon_conversation_id"]) is None:
        return "쪽지 정보 불일치"
    if notification["anon_hidden"] is not False:
        return "숨김 쪽지"
    if notification["anon_read"] is not False:
        return "이미 읽은 쪽지"
    if notification["anon_receiver_active"] is not True:
        return "받는 회원 비활성"
    if notification["anon_sender_active"] is not True:
        return "보낸 회원 비활성"
    if notification["anon_blocked"] is not False:
        return "차단 관계"
    return None
