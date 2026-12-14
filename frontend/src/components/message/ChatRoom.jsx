import { memo, useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import AnonymousAvatar from './AnonymousAvatar'
import BlockConfirmModal from './BlockConfirmModal'
import ChatComposer from './ChatComposer'
import ReportModal from '../report/ReportModal'
import { messageApi } from '../../services/messageApi'
import messagePolicy from '../../utils/messagePolicy'
import {
  buildChatTimeline,
  conversationSourceLabel,
  conversationTitle,
  createPoller,
  formatChatTime,
  isNearBottom,
  mergeMessages,
  messageErrorText,
  notifyUnreadCount,
} from '../../utils/messages'
import { blockErrorText } from '../../utils/reports'

const LONG_PRESS_MS = 550
const isPageVisible = () => document.visibilityState === 'visible'

/** 말풍선 한 줄. 받은 메시지는 왼쪽(익명 프로필), 내 메시지는 오른쪽. 내용이 같으면 다시 그리지 않는다. */
const ChatBubble = memo(function ChatBubble({ row, onReport }) {
  const { message, showProfile, showTime, groupStart, groupEnd } = row
  const mine = message.is_mine
  const pressTimer = useRef(null)
  const cancelPress = () => {
    window.clearTimeout(pressTimer.current)
    pressTimer.current = null
  }
  // 모바일: 받은 메시지를 길게 누르면 신고 창을 연다(PC는 옆의 ⋯ 버튼).
  const touchHandlers = mine ? {} : {
    onPointerDown: (event) => {
      if (event.pointerType !== 'touch') return
      cancelPress()
      pressTimer.current = window.setTimeout(() => onReport(message.id), LONG_PRESS_MS)
    },
    onPointerUp: cancelPress,
    onPointerMove: cancelPress,
    onPointerCancel: cancelPress,
    onPointerLeave: cancelPress,
  }
  useEffect(() => cancelPress, [])

  const time = showTime && (
    <time className="chat-time" dateTime={message.created_at}>{formatChatTime(message.created_at)}</time>
  )
  return (
    <div className={`chat-row ${mine ? 'is-mine' : 'is-theirs'}${groupStart ? ' group-start' : ''}${groupEnd ? ' group-end' : ''}`}>
      {!mine && <div className="chat-avatar-slot">{showProfile && <AnonymousAvatar size="sm" />}</div>}
      <div className="chat-content">
        {showProfile && <span className="chat-sender">익명</span>}
        <div className="chat-line">
          {mine && time}
          <p className="chat-bubble" {...touchHandlers}>{message.body}</p>
          {!mine && time}
          {!mine && (
            <button type="button" className="chat-report-button" aria-label="이 메시지 신고"
              title="신고" onClick={() => onReport(message.id)}>
              <svg viewBox="0 0 24 24" aria-hidden="true" focusable="false">
                <circle cx="5" cy="12" r="1.6" /><circle cx="12" cy="12" r="1.6" /><circle cx="19" cy="12" r="1.6" />
              </svg>
            </button>
          )}
        </div>
      </div>
    </div>
  )
})

/** 대화방 머리글의 더보기 메뉴. 바깥을 누르거나 Escape로 닫는다. */
function RoomMenu({ items }) {
  const [open, setOpen] = useState(false)
  const ref = useRef(null)
  useEffect(() => {
    if (!open) return undefined
    const close = (event) => {
      if (event.type === 'keydown' ? event.key === 'Escape' : !ref.current?.contains(event.target)) setOpen(false)
    }
    document.addEventListener('mousedown', close)
    document.addEventListener('touchstart', close)
    document.addEventListener('keydown', close)
    return () => {
      document.removeEventListener('mousedown', close)
      document.removeEventListener('touchstart', close)
      document.removeEventListener('keydown', close)
    }
  }, [open])
  return (
    <div className="chat-menu" ref={ref}>
      <button type="button" className="chat-icon-button" aria-label="대화방 메뉴" aria-haspopup="menu"
        aria-expanded={open} onClick={() => setOpen((value) => !value)}>
        <svg viewBox="0 0 24 24" aria-hidden="true" focusable="false">
          <circle cx="12" cy="5" r="1.7" /><circle cx="12" cy="12" r="1.7" /><circle cx="12" cy="19" r="1.7" />
        </svg>
      </button>
      {open && (
        <ul className="chat-menu-list" role="menu">
          {items.map((item) => (
            <li key={item.key} role="none">
              <button type="button" role="menuitem" className={item.danger ? 'is-danger' : ''}
                onClick={() => {
                  setOpen(false)
                  item.onSelect()
                }}>
                {item.label}
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}

/**
 * 대화방. key={conversationId}로 렌더링해 대화방을 바꾸면 상태·요청·타이머를 모두 새로 시작한다.
 * - 진입: 머리글 정보 + 최신 30건 → 맨 아래로 스크롤
 * - 열린 대화방만 12초마다 새 메시지 확인(after_id), 화면이 숨겨지면 멈추고 돌아오면 즉시 확인, 실패 시 간격 증가
 * - 읽음: 화면에 표시한 마지막 메시지 ID까지(화면이 보일 때만)
 */
export default function ChatRoom({ conversationId, initialUnread, onActivity, onRead, onBlocksChanged, onBack, onNotice }) {
  const navigate = useNavigate()
  const [detail, setDetail] = useState(null)
  const [messages, setMessages] = useState([])
  const [status, setStatus] = useState({ loading: true, error: '' })
  const [hasMore, setHasMore] = useState(false)
  const [older, setOlder] = useState({ loading: false, error: '' })
  const [newHint, setNewHint] = useState(false)
  const [blockState, setBlockState] = useState({ open: false, busy: false, error: '' })
  const [unblocking, setUnblocking] = useState(false)
  const [reportTarget, setReportTarget] = useState(null)
  const [visibleTick, setVisibleTick] = useState(0)

  const scrollRef = useRef(null)
  const pendingScroll = useRef(null)
  const messagesRef = useRef(messages)
  const lastMarkedRef = useRef(0)
  const disposedRef = useRef(false)
  const pollAbortRef = useRef(null)
  const olderLoadingRef = useRef(false)
  messagesRef.current = messages

  useEffect(() => {
    disposedRef.current = false
    return () => {
      disposedRef.current = true
      pollAbortRef.current?.abort()
    }
  }, [])

  const loadLatest = useCallback(async (signal) => {
    const page = await messageApi.messages(conversationId, { signal })
    if (disposedRef.current) return
    pendingScroll.current = 'bottom'
    setMessages(page.items)
    setHasMore(page.has_more)
    setNewHint(false)
  }, [conversationId])

  // 진입: 머리글 정보와 최신 메시지를 함께 불러온다.
  useEffect(() => {
    const controller = new AbortController()
    Promise.all([
      messageApi.conversation(conversationId, { signal: controller.signal }),
      loadLatest(controller.signal),
    ])
      .then(([info]) => {
        if (disposedRef.current) return
        setDetail(info)
        setStatus({ loading: false, error: '' })
        // 목록에서 안 읽은 메시지가 없다고 확인된 대화방은 진입만으로 읽음 요청을 보내지 않는다.
        if (initialUnread === 0) lastMarkedRef.current = messagesRef.current.at(-1)?.id ?? 0
      })
      .catch((error) => {
        if (error.name === 'AbortError' || disposedRef.current) return
        setStatus({
          loading: false,
          error: error.status === 404 ? '대화방을 찾을 수 없거나 볼 수 있는 권한이 없습니다.'
            : messageErrorText(error, '대화방을 불러오지 못했습니다.'),
        })
      })
    return () => controller.abort()
    // initialUnread는 진입 시점 값만 쓴다.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [conversationId, loadLatest])

  // 새 메시지 확인(증분). 응답이 늦게 와도 대화방을 떠났으면 반영하지 않는다.
  const fetchNewer = useCallback(async () => {
    const controller = new AbortController()
    pollAbortRef.current = controller
    const afterId = messagesRef.current.at(-1)?.id ?? 0
    const page = await messageApi.messages(conversationId, { afterId, signal: controller.signal })
    if (disposedRef.current) return
    if (page.reset) {
      await loadLatest(controller.signal)
      return
    }
    if (!page.items.length) return
    const element = scrollRef.current
    const nearBottom = !element || isNearBottom(element)
    pendingScroll.current = nearBottom ? 'bottom' : 'hint'
    setMessages((current) => mergeMessages(current, page.items))
  }, [conversationId, loadLatest])

  const ready = !status.loading && !status.error
  useEffect(() => {
    if (!ready) return undefined
    const poller = createPoller({
      run: fetchNewer,
      intervalMs: messagePolicy.polling.intervalMs,
      maxIntervalMs: messagePolicy.polling.maxIntervalMs,
      isVisible: isPageVisible,
    })
    poller.start()
    const wake = () => {
      poller.wake()
      if (isPageVisible()) setVisibleTick((value) => value + 1)
    }
    window.addEventListener('focus', wake)
    document.addEventListener('visibilitychange', wake)
    return () => {
      poller.stop()
      pollAbortRef.current?.abort()
      window.removeEventListener('focus', wake)
      document.removeEventListener('visibilitychange', wake)
    }
  }, [ready, fetchNewer])

  // 스크롤: 진입·내가 보냄 → 맨 아래 / 이전 대화 불러옴 → 보던 위치 유지 / 새 메시지 → 아래 근처일 때만 내림
  // 메시지 목록은 머리글 정보까지 받은 뒤(ready) 그려지므로 그때 처리한다.
  useLayoutEffect(() => {
    if (!ready) return
    const element = scrollRef.current
    const pending = pendingScroll.current
    pendingScroll.current = null
    if (!element || !pending) return
    if (pending === 'bottom') {
      element.scrollTop = element.scrollHeight
      setNewHint(false)
    } else if (pending === 'hint') {
      setNewHint(true)
    } else if (pending.type === 'preserve') {
      element.scrollTop = element.scrollHeight - pending.height + pending.top
    }
  }, [messages, ready])

  // 목록(미리보기·순서)과 헤더 Badge를 최신 메시지에 맞춘다.
  const last = messages.at(-1)
  useEffect(() => {
    if (!last) return
    onActivity(conversationId, { preview: last.body, last_message_at: last.created_at, last_is_mine: last.is_mine })
  }, [conversationId, last, onActivity])

  // 읽음: 표시한 마지막 메시지까지. 같은 범위는 다시 보내지 않고, 화면이 숨겨져 있으면 돌아왔을 때 보낸다.
  useEffect(() => {
    if (!ready || !last || last.id <= lastMarkedRef.current || !isPageVisible()) return
    if (!messages.some((message) => !message.is_mine && message.id > lastMarkedRef.current)) {
      lastMarkedRef.current = last.id
      return
    }
    const previous = lastMarkedRef.current
    lastMarkedRef.current = last.id
    messageApi.markRead(conversationId, last.id)
      .then((result) => {
        notifyUnreadCount(result.total_unread_count, globalThis, result.capped)
        if (!disposedRef.current) onRead(conversationId)
      })
      .catch(() => {
        // 다음 새 메시지·화면 복귀 때 다시 시도한다.
        if (lastMarkedRef.current === last.id) lastMarkedRef.current = previous
      })
  }, [ready, last, messages, conversationId, onRead, visibleTick])

  const loadOlder = useCallback(async () => {
    const first = messagesRef.current[0]
    if (olderLoadingRef.current || !first) return
    olderLoadingRef.current = true
    setOlder({ loading: true, error: '' })
    try {
      const page = await messageApi.messages(conversationId, { beforeId: first.id })
      if (disposedRef.current) return
      const element = scrollRef.current
      pendingScroll.current = element ? { type: 'preserve', height: element.scrollHeight, top: element.scrollTop } : null
      setMessages((current) => mergeMessages(current, page.items))
      setHasMore(page.has_more)
      setOlder({ loading: false, error: '' })
    } catch (error) {
      if (!disposedRef.current) setOlder({ loading: false, error: messageErrorText(error, '이전 메시지를 불러오지 못했습니다.') })
    } finally {
      olderLoadingRef.current = false
    }
  }, [conversationId])

  function onScroll(event) {
    const element = event.currentTarget
    if (newHint && isNearBottom(element)) setNewHint(false)
    if (hasMore && !older.error && element.scrollTop < 40) loadOlder()
  }

  function scrollToBottom() {
    const element = scrollRef.current
    if (element) element.scrollTo({ top: element.scrollHeight, behavior: 'smooth' })
    setNewHint(false)
  }

  const send = useCallback(async (body, clientMessageId) => {
    try {
      const saved = await messageApi.reply(conversationId, { body, clientMessageId })
      if (disposedRef.current) return
      pendingScroll.current = 'bottom'
      setMessages((current) => mergeMessages(current, [
        { id: saved.id, body: saved.body, created_at: saved.created_at, is_mine: true },
      ]))
    } catch (error) {
      if (error.status === 403 && !disposedRef.current) setDetail((current) => current && { ...current, blocked_by_me: true })
      throw error
    }
  }, [conversationId])

  const openReport = useCallback((messageId) => setReportTarget({ type: 'MESSAGE', id: messageId }), [])
  const closeReport = useCallback(() => setReportTarget(null), [])
  const closeBlock = useCallback(() => setBlockState((current) => ({ ...current, open: false, error: '' })), [])

  async function confirmBlock() {
    if (blockState.busy) return
    setBlockState((current) => ({ ...current, busy: true, error: '' }))
    try {
      await messageApi.block(conversationId)
      if (disposedRef.current) return
      setBlockState({ open: false, busy: false, error: '' })
      setDetail((current) => ({ ...current, blocked_by_me: true }))
      onBlocksChanged()
      onNotice('차단했어요. 이 대화 상대와는 새 메시지를 주고받을 수 없어요.')
    } catch (error) {
      if (!disposedRef.current) setBlockState((current) => ({ ...current, busy: false, error: blockErrorText(error) }))
    }
  }

  async function unblock() {
    if (unblocking) return
    setUnblocking(true)
    try {
      await messageApi.unblock(conversationId)
      if (disposedRef.current) return
      setDetail((current) => ({ ...current, blocked_by_me: false }))
      onBlocksChanged()
      onNotice('차단을 해제했어요.')
    } catch (error) {
      onNotice(blockErrorText(error, '차단을 해제하지 못했습니다. 잠시 후 다시 시도해주세요.'))
    } finally {
      if (!disposedRef.current) setUnblocking(false)
    }
  }

  const timeline = useMemo(() => buildChatTimeline(messages), [messages])

  const menuItems = []
  if (detail?.source_board_id && detail?.source_post_id) {
    menuItems.push({
      key: 'source',
      label: '원본 게시글 보기',
      onSelect: () => navigate(`/board/${detail.source_board_id}/posts/${detail.source_post_id}`),
    })
  }
  if (detail) {
    menuItems.push(detail.blocked_by_me
      ? { key: 'unblock', label: '차단 해제', onSelect: unblock }
      : { key: 'block', label: '사용자 차단', danger: true, onSelect: () => setBlockState({ open: true, busy: false, error: '' }) })
    menuItems.push({
      key: 'report',
      label: '신고하기',
      onSelect: () => onNotice(messages.some((message) => !message.is_mine)
        ? '신고할 메시지 옆 ⋯ 버튼을 누르거나, 모바일에서는 메시지를 길게 눌러 신고해주세요.'
        : '상대방이 보낸 메시지만 신고할 수 있어요.'),
    })
  }

  return (
    <section className="chat-room" aria-label="대화방">
      <header className="chat-header">
        <button type="button" className="chat-icon-button chat-back" aria-label="대화 목록으로" onClick={onBack}>
          <svg viewBox="0 0 24 24" aria-hidden="true" focusable="false"><path d="m15 5-7 7 7 7" /></svg>
        </button>
        <AnonymousAvatar size="sm" />
        <div className="chat-header-text">
          <h2 className="chat-title">{detail ? conversationTitle(detail) : '대화방'}</h2>
          <p className="chat-subtitle">
            {detail ? `익명 · ${conversationSourceLabel(detail)}` : status.error ? '익명' : '익명 · 불러오는 중'}
          </p>
        </div>
        {!!menuItems.length && <RoomMenu items={menuItems} />}
      </header>

      <div className="chat-scroll" ref={scrollRef} onScroll={onScroll} aria-busy={status.loading}>
        {status.loading && <p className="messages-status" role="status">대화를 불러오는 중...</p>}
        {status.error && (
          <div className="chat-load-error" role="alert">
            <p>{status.error}</p>
            <button type="button" className="button ghost" onClick={onBack}>대화 목록으로</button>
          </div>
        )}
        {ready && (hasMore || older.loading || older.error) && (
          <div className="chat-older">
            {older.error && <span className="chat-older-error">{older.error}</span>}
            <button type="button" className="chat-older-button" disabled={older.loading} onClick={loadOlder}>
              {older.loading ? '불러오는 중...' : older.error ? '다시 시도' : '이전 메시지 보기'}
            </button>
          </div>
        )}
        {ready && (
          <ol className="chat-timeline" aria-label="메시지">
            {timeline.map((row) => (row.type === 'date' ? (
              <li key={row.key} className="chat-date"><span>{row.label}</span></li>
            ) : (
              <li key={row.key}><ChatBubble row={row} onReport={openReport} /></li>
            )))}
          </ol>
        )}
      </div>

      {newHint && (
        <button type="button" className="chat-new-hint" onClick={scrollToBottom}>새 메시지 ↓</button>
      )}

      {ready && (detail?.blocked_by_me ? (
        <div className="chat-blocked" role="status">
          <p>차단한 대화방이에요. 차단을 해제하면 다시 메시지를 보낼 수 있어요.</p>
          <button type="button" className="button ghost" disabled={unblocking} onClick={unblock}>
            {unblocking ? '해제 중…' : '차단 해제'}
          </button>
        </div>
      ) : (
        <ChatComposer onSend={send} />
      ))}

      <BlockConfirmModal
        open={blockState.open}
        busy={blockState.busy}
        error={blockState.error}
        onCancel={closeBlock}
        onConfirm={confirmBlock}
      />
      <ReportModal
        target={reportTarget}
        onClose={closeReport}
        onReported={() => {
          setReportTarget(null)
          onNotice('신고가 접수되었습니다. 운영자가 확인할게요.')
        }}
      />
    </section>
  )
}
