import { memo } from 'react'
import AnonymousAvatar from './AnonymousAvatar'
import { conversationTitle, formatConversationTime, unreadBadgeLabel } from '../../utils/messages'

const ConversationRow = memo(function ConversationRow({ item, active, onSelect }) {
  const unread = item.unread_count > 0
  const preview = item.preview ? `${item.last_is_mine ? '나: ' : ''}${item.preview}` : '메시지가 없어요.'
  return (
    <li>
      <button
        type="button"
        className={`conversation-row${unread ? ' is-unread' : ''}${active ? ' is-active' : ''}`}
        aria-current={active ? 'true' : undefined}
        onClick={() => onSelect(item.id)}
      >
        <AnonymousAvatar />
        <span className="conversation-body">
          <span className="conversation-top">
            <span className="conversation-title">
              <span className="conversation-kind">{item.source_type === 'COMMENT' ? '댓글' : '게시글'}</span>
              {conversationTitle(item)}
            </span>
            <time dateTime={item.last_message_at}>{formatConversationTime(item.last_message_at)}</time>
          </span>
          <span className="conversation-bottom">
            <span className="conversation-preview">{preview}</span>
            {unread && (
              <span className="conversation-unread" aria-label={`안 읽은 메시지 ${item.unread_count}개`}>
                {unreadBadgeLabel(item.unread_count)}
              </span>
            )}
          </span>
        </span>
      </button>
    </li>
  )
})

/** 대화 목록(최근 메시지 순). 상대방은 모두 '익명'이라 원문 제목으로 대화방을 구분한다. */
export default function ConversationList({ list, activeId, onSelect, onMore, onRetry }) {
  if (!list.loaded && list.loading) {
    return (
      <div className="conversation-skeleton" role="status" aria-label="대화 목록을 불러오는 중">
        {[0, 1, 2, 3].map((key) => <span key={key} />)}
      </div>
    )
  }
  return (
    <div className="conversation-list-wrap" aria-busy={list.loading}>
      {list.error && (
        <div className="messages-error" role="alert">
          <span>{list.error}</span>
          <button type="button" className="button ghost" onClick={onRetry}>다시 시도</button>
        </div>
      )}
      {list.loaded && !list.items.length && !list.error && (
        <p className="messages-empty">
          아직 주고받은 쪽지가 없어요.<br />게시글이나 댓글의 ‘쪽지’ 버튼으로 대화를 시작해보세요.
        </p>
      )}
      {!!list.items.length && (
        <ul className="conversation-list" aria-label="대화 목록">
          {list.items.map((item) => (
            <ConversationRow key={item.id} item={item} active={item.id === activeId} onSelect={onSelect} />
          ))}
        </ul>
      )}
      {list.nextCursor && !list.error && (
        <button type="button" className="button ghost messages-more" disabled={list.loading} onClick={onMore}>
          {list.loading ? '불러오는 중...' : '이전 대화 더 보기'}
        </button>
      )}
    </div>
  )
}
