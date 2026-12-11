import { apiRequest } from './apiClient'

/**
 * 익명 쪽지 대화방 API(#213).
 * - 최초 발송은 게시글/댓글 ID로 받는 사람을 지정한다(서버가 작성자를 찾고 대화방을 만들거나 재사용).
 * - 답장은 대화방 ID와 본문만 보낸다. 회원 ID는 어떤 요청에도 넣지 않는다.
 */
export const messageApi = {
  /** sourceType: 'POST' | 'COMMENT'. clientMessageId를 재사용하면 서버가 중복 저장하지 않는다. 응답: { id, created_at, conversation_id } */
  send({ sourceType, sourceId, body, clientMessageId }) {
    return apiRequest('/messages', {
      method: 'POST',
      body: JSON.stringify({
        source_type: sourceType,
        source_id: sourceId,
        body,
        client_message_id: clientMessageId,
      }),
    })
  },

  /** 내 대화방 목록(마지막 메시지 최신순). beforeId는 이전 응답의 next_cursor. */
  conversations({ beforeId, signal } = {}) {
    const query = beforeId ? `?before_id=${encodeURIComponent(beforeId)}` : ''
    return apiRequest(`/messages/conversations${query}`, { signal, cache: 'no-store' })
  },

  /** 대화방 머리글 정보(원문 제목·이동 가능 여부·내가 차단했는지). */
  conversation(conversationId, { signal } = {}) {
    return apiRequest(`/messages/conversations/${conversationId}`, { signal, cache: 'no-store' })
  },

  /**
   * 메시지. 기본은 최신 30건, beforeId는 이전 대화, afterId는 그 이후 새 메시지(polling).
   * 응답 items는 오래된 → 최신 순. reset이면 새 메시지가 너무 많아 처음부터 다시 불러와야 한다.
   */
  messages(conversationId, { beforeId, afterId, signal } = {}) {
    const params = new URLSearchParams()
    if (beforeId != null) params.set('before_id', beforeId)
    if (afterId != null) params.set('after_id', afterId)
    const query = params.toString() ? `?${params}` : ''
    return apiRequest(`/messages/conversations/${conversationId}/messages${query}`, { signal, cache: 'no-store' })
  },

  /** 대화방 답장. 응답: { id, created_at, conversation_id, body, is_mine } */
  reply(conversationId, { body, clientMessageId }) {
    return apiRequest(`/messages/conversations/${conversationId}/messages`, {
      method: 'POST',
      body: JSON.stringify({ body, client_message_id: clientMessageId }),
    })
  },

  /** 화면에 표시한 마지막 메시지까지 읽음 처리. 응답: { unread_count, total_unread_count, capped } */
  markRead(conversationId, lastMessageId) {
    return apiRequest(`/messages/conversations/${conversationId}/read`, {
      method: 'PATCH',
      body: JSON.stringify({ last_message_id: lastMessageId }),
    })
  },

  unreadCount({ signal } = {}) {
    return apiRequest('/messages/unread-count', { signal, cache: 'no-store' })
  },

  /** 대화방 상대 차단. 응답: { blocked: true } */
  block(conversationId) {
    return apiRequest(`/messages/conversations/${conversationId}/block`, { method: 'POST' })
  },

  /** 이 대화방에서 내가 건 차단 해제(204). */
  unblock(conversationId) {
    return apiRequest(`/messages/conversations/${conversationId}/block`, { method: 'DELETE' })
  },

  /** 내가 차단한 대화방 목록. 차단 관리 화면을 열 때만 호출한다. */
  blocks({ signal } = {}) {
    return apiRequest('/messages/blocks', { signal, cache: 'no-store' })
  },
}
