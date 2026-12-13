"""익명 쪽지 대화방 API(#213). 모든 API는 로그인 세션이 필요하다(get_current_member_id → 401).

- POST   /api/messages                                       게시글/댓글 작성자에게 보내기(대화방 자동 생성·재사용)
- GET    /api/messages/unread-count                          전체 미읽음 수(헤더 Badge)
- GET    /api/messages/conversations?before_id=              내 대화방 목록(마지막 메시지 최신순 20개씩)
- GET    /api/messages/conversations/{id}                    대화방 머리글 정보(원문 제목·이동 가능 여부·내 차단 여부)
- GET    /api/messages/conversations/{id}/messages           메시지(최신 30건, ?before_id 이전, ?after_id 새 메시지)
- POST   /api/messages/conversations/{id}/messages           대화방 답장
- PATCH  /api/messages/conversations/{id}/read               {last_message_id}까지 읽음 처리
- POST   /api/messages/conversations/{id}/block              대화방 상대 차단
- DELETE /api/messages/conversations/{id}/block              이 대화방의 내 차단 해제
- GET    /api/messages/blocks                                내가 차단한 대화방 목록

받은/보낸 쪽지함(/inbox, /sent), 쪽지 단건 상세·읽음, 쪽지 ID 기준 차단 API는 대화방 구조로 대체되어 제거했다.
"""
from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query, Response, status

from app.core.auth import get_current_member_id
from app.schemas.message import (
    BlockList,
    BlockResult,
    ConversationDetail,
    ConversationMessagePage,
    ConversationPage,
    ConversationRead,
    ConversationReadResult,
    MessageSend,
    MessageSent,
    ReplySend,
    ReplySent,
    UnreadCount,
)
from app.services import message_service

router = APIRouter(prefix="/api/messages", tags=["messages"])

BIGINT_MAX = 9_223_372_036_854_775_807
ConversationId = Annotated[int, Path(ge=1, le=BIGINT_MAX)]
CursorId = Annotated[int | None, Query(ge=1, le=BIGINT_MAX)]


@router.post("", response_model=MessageSent, status_code=status.HTTP_201_CREATED)
def send_message(payload: MessageSend, member_id: int = Depends(get_current_member_id)):
    return message_service.send_message(
        member_id, payload.source_type, payload.source_id, payload.body, payload.client_message_id
    )


@router.get("/unread-count", response_model=UnreadCount)
def get_unread_count(member_id: int = Depends(get_current_member_id)):
    return message_service.unread_count(member_id)


@router.get("/conversations", response_model=ConversationPage)
def list_conversations(before_id: CursorId = None, member_id: int = Depends(get_current_member_id)):
    return message_service.list_conversations(member_id, before_id)


@router.get("/conversations/{conversation_id}", response_model=ConversationDetail)
def get_conversation(conversation_id: ConversationId, member_id: int = Depends(get_current_member_id)):
    return message_service.get_conversation(member_id, conversation_id)


@router.get("/conversations/{conversation_id}/messages", response_model=ConversationMessagePage)
def list_conversation_messages(
    conversation_id: ConversationId,
    before_id: CursorId = None,
    after_id: Annotated[int | None, Query(ge=0, le=BIGINT_MAX)] = None,
    member_id: int = Depends(get_current_member_id),
):
    return message_service.list_messages(member_id, conversation_id, before_id, after_id)


@router.post(
    "/conversations/{conversation_id}/messages",
    response_model=ReplySent,
    status_code=status.HTTP_201_CREATED,
)
def reply(conversation_id: ConversationId, payload: ReplySend, member_id: int = Depends(get_current_member_id)):
    return message_service.reply(member_id, conversation_id, payload.body, payload.client_message_id)


@router.patch("/conversations/{conversation_id}/read", response_model=ConversationReadResult)
def mark_conversation_read(
    conversation_id: ConversationId, payload: ConversationRead, member_id: int = Depends(get_current_member_id)
):
    return message_service.mark_read(member_id, conversation_id, payload.last_message_id)


@router.post("/conversations/{conversation_id}/block", response_model=BlockResult)
def block_conversation(conversation_id: ConversationId, member_id: int = Depends(get_current_member_id)):
    return message_service.block_conversation(member_id, conversation_id)


@router.delete("/conversations/{conversation_id}/block", status_code=status.HTTP_204_NO_CONTENT)
def unblock_conversation(conversation_id: ConversationId, member_id: int = Depends(get_current_member_id)):
    message_service.unblock_conversation(member_id, conversation_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/blocks", response_model=BlockList)
def list_blocks(member_id: int = Depends(get_current_member_id)):
    return message_service.list_blocks(member_id)
