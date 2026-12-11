"""익명 쪽지 대화방 API 요청·응답 형식(#213).

응답 모델에는 발신자·수신자 회원 ID, 닉네임, Discord 정보 등 상대방을 식별할 수 있는 필드를 두지 않는다.
response_model이 정의되지 않은 값을 걸러내므로 SQL이 실수로 컬럼을 더 읽어도 응답에 나가지 않는다.
"""
from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.core.message_policy import BODY_MAX_LENGTH


class MessageSend(BaseModel):
    """받는 사람은 회원 ID가 아니라 게시글/댓글 ID로 지정한다. 서버가 실제 작성자를 찾는다."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    source_type: Literal["POST", "COMMENT"]
    source_id: int = Field(ge=1, le=9_223_372_036_854_775_807)
    body: str = Field(min_length=1, max_length=BODY_MAX_LENGTH)
    # 같은 키로 다시 보내면 새로 저장하지 않고 처음 저장한 쪽지를 반환한다(중복 발송 방지).
    client_message_id: UUID


class MessageSent(BaseModel):
    """최초 발송 결과. 화면은 conversation_id로 대화방으로 이동할 수 있다."""

    id: int
    created_at: datetime
    conversation_id: int


class ReplySend(BaseModel):
    """대화방 답장. 받는 사람은 보내지 않는다. 서버가 대화방 참여자에서 상대를 찾는다."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    body: str = Field(min_length=1, max_length=BODY_MAX_LENGTH)
    client_message_id: UUID


class ConversationMessage(BaseModel):
    """대화방의 메시지 한 건. is_mine으로 좌우 말풍선을 나눈다. 회원 ID는 없다."""

    id: int
    body: str
    created_at: datetime
    is_mine: bool


class ReplySent(ConversationMessage):
    conversation_id: int


class ConversationMessagePage(BaseModel):
    # 항상 오래된 → 최신 순
    items: list[ConversationMessage]
    # 더 이전 메시지가 있는지(기본·before_id 조회)
    has_more: bool = False
    # after_id 이후 새 메시지가 한도를 넘었는지. True면 화면이 최신 페이지를 다시 불러온다.
    reset: bool = False


class ConversationSummary(BaseModel):
    """대화 목록 한 줄. 상대방은 항상 익명이며, 원문 제목과 마지막 메시지로만 구분한다."""

    id: int
    source_type: Literal["POST", "COMMENT"]
    # 원문이 삭제됐거나 볼 수 없으면 None(화면에서 대체 제목 표시)
    source_title: str | None = None
    preview: str
    last_message_at: datetime
    last_is_mine: bool
    unread_count: int


class ConversationPage(BaseModel):
    items: list[ConversationSummary]
    # 다음 페이지 요청 시 before_id로 전달한다(정렬 기준 메시지 ID). 더 없으면 None.
    next_cursor: int | None = None


class ConversationDetail(BaseModel):
    id: int
    source_type: Literal["POST", "COMMENT"]
    source_title: str | None = None
    # 원문을 지금도 볼 수 있을 때만 이동 정보를 준다.
    source_board_id: int | None = None
    source_post_id: int | None = None
    # 이 대화방에서 내가 차단했는지(다른 대화방의 차단은 반영하지 않음)
    blocked_by_me: bool = False


class ConversationRead(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # 화면에 표시한 마지막 메시지 ID. 이 ID까지만 읽음 처리한다.
    last_message_id: int = Field(ge=1, le=9_223_372_036_854_775_807)


class ConversationReadResult(BaseModel):
    conversation_id: int
    unread_count: int
    total_unread_count: int
    capped: bool = False


class UnreadCount(BaseModel):
    unread_count: int
    # unread_count가 상한(capped)에 걸렸는지. 화면은 "99+"처럼 표시한다.
    capped: bool = False


class BlockResult(BaseModel):
    """새로 차단했는지·이미 차단했는지 구분하지 않는다."""

    blocked: bool = True


class BlockItem(BaseModel):
    """차단 관리 목록 한 줄. 상대방은 '익명'이며, 차단한 대화방 문맥으로만 구분한다."""

    conversation_id: int
    created_at: datetime
    source_type: Literal["POST", "COMMENT"]
    source_title: str | None = None


class BlockList(BaseModel):
    items: list[BlockItem]
