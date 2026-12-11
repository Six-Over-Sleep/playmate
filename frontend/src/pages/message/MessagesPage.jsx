import { useCallback, useEffect, useRef, useState } from 'react'
import { useLocation, useNavigate } from 'react-router-dom'
import ChatRoom from '../../components/message/ChatRoom'
import ConversationList from '../../components/message/ConversationList'
import { messageApi } from '../../services/messageApi'
import messagePolicy from '../../utils/messagePolicy'
import { formatBoardDate } from '../../utils/board'
import {
  appendPage,
  conversationSourceLabel,
  conversationTitle,
  createThrottledLoader,
  messageErrorText,
  parseMessagesPath,
  previewText,
  requestUnreadRefresh,
  updateConversation,
} from '../../utils/messages'
import { blockErrorText } from '../../utils/reports'

const EMPTY_LIST = { items: [], nextCursor: null, loading: false, loaded: false, error: '' }
const EMPTY_BLOCKS = { items: [], loading: false, loaded: false, error: '' }
const LIST_REFRESH_MIN_MS = 15_000

/**
 * 화면 높이를 헤더 아래 남은 공간에 맞춘다(헤더 높이는 화면 폭마다 달라 실제 값을 잰다).
 * 모바일 키보드가 올라오면 visualViewport 높이에 맞춰 입력창이 키보드 위에 남게 한다.
 */
function useViewportFit(pageRef) {
  useEffect(() => {
    const page = pageRef.current
    const header = document.querySelector('.app-header')
    if (!page) return undefined
    const apply = () => {
      page.style.setProperty('--messages-offset', `${header?.offsetHeight ?? 0}px`)
      const viewport = window.visualViewport
      if (viewport) page.style.setProperty('--messages-viewport-h', `${Math.round(viewport.height)}px`)
    }
    apply()
    const observer = header && typeof ResizeObserver !== 'undefined' ? new ResizeObserver(apply) : null
    if (observer) observer.observe(header)
    window.visualViewport?.addEventListener('resize', apply)
    window.addEventListener('resize', apply)
    return () => {
      observer?.disconnect()
      window.visualViewport?.removeEventListener('resize', apply)
      window.removeEventListener('resize', apply)
    }
  }, [pageRef])
}

/** 내가 차단한 대화방. 상대 정보 없이 원문 제목만 보여준다. */
function BlockManager({ refreshKey, onOpen, onBack, onNotice, onChanged }) {
  const [blocks, setBlocks] = useState(EMPTY_BLOCKS)
  const [busyId, setBusyId] = useState(null)

  const load = useCallback(async (signal) => {
    setBlocks((current) => ({ ...current, loading: true, error: '' }))
    try {
      const result = await messageApi.blocks({ signal })
      setBlocks({ items: result.items, loading: false, loaded: true, error: '' })
    } catch (error) {
      if (error.name === 'AbortError') return
      setBlocks((current) => ({ ...current, loading: false, error: messageErrorText(error, '차단 목록을 불러오지 못했습니다.') }))
    }
  }, [])

  useEffect(() => {
    const controller = new AbortController()
    load(controller.signal)
    return () => controller.abort()
  }, [load, refreshKey])

  async function unblock(conversationId) {
    if (busyId != null) return
    setBusyId(conversationId)
    try {
      await messageApi.unblock(conversationId)
      setBlocks((current) => ({ ...current, items: current.items.filter((item) => item.conversation_id !== conversationId) }))
      onChanged()
      onNotice('차단을 해제했어요.')
    } catch (error) {
      setBlocks((current) => ({ ...current, error: blockErrorText(error, '차단을 해제하지 못했습니다. 잠시 후 다시 시도해주세요.') }))
    } finally {
      setBusyId(null)
    }
  }

  return (
    <section className="block-manager" aria-busy={blocks.loading}>
      <header className="chat-header">
        <button type="button" className="chat-icon-button chat-back" aria-label="대화 목록으로" onClick={onBack}>
          <svg viewBox="0 0 24 24" aria-hidden="true" focusable="false"><path d="m15 5-7 7 7 7" /></svg>
        </button>
        <div className="chat-header-text">
          <h2 className="chat-title">차단 관리</h2>
          <p className="chat-subtitle">해제하면 상대방도 나를 차단하지 않은 경우 다시 메시지를 주고받을 수 있어요.</p>
        </div>
      </header>
      <div className="block-manager-body">
        {blocks.error && (
          <div className="messages-error" role="alert">
            <span>{blocks.error}</span>
            <button type="button" className="button ghost" onClick={() => load()}>다시 시도</button>
          </div>
        )}
        {!blocks.loaded && blocks.loading && <p className="messages-status" role="status">차단 목록을 불러오는 중...</p>}
        {blocks.loaded && !blocks.items.length && !blocks.error && <p className="messages-empty">차단한 대화가 없어요.</p>}
        {!!blocks.items.length && (
          <ul className="block-list">
            {blocks.items.map((item) => (
              <li key={item.conversation_id} className="block-row">
                <button type="button" className="block-row-info" onClick={() => onOpen(item.conversation_id)}>
                  <strong>{conversationTitle(item)}</strong>
                  <span>{conversationSourceLabel(item)} · 차단 {formatBoardDate(item.created_at)}</span>
                </button>
                <button type="button" className="button ghost block-row-action" disabled={busyId != null}
                  onClick={() => unblock(item.conversation_id)}>
                  {busyId === item.conversation_id ? '해제 중…' : '차단 해제'}
                </button>
              </li>
            ))}
          </ul>
        )}
      </div>
    </section>
  )
}

/**
 * 익명 쪽지(채팅형). PC는 왼쪽 대화 목록 + 오른쪽 대화방, 모바일은 목록 → 대화방 전체 화면.
 * 회원이 바뀌면 App이 key로 새로 그려 이전 회원의 목록·메시지가 남지 않는다.
 */
export default function MessagesPage() {
  const location = useLocation()
  const navigate = useNavigate()
  const { view, conversationId } = parseMessagesPath(location.pathname)
  const [list, setList] = useState(EMPTY_LIST)
  const [notice, setNotice] = useState('')
  const [blocksVersion, setBlocksVersion] = useState(0)
  const pageRef = useRef(null)
  const listSeq = useRef(0)
  const aliveRef = useRef(true)
  const listRef = useRef(list)
  listRef.current = list
  useViewportFit(pageRef)

  // 첫 페이지 다시 불러오기는 늦게 도착한 이전 응답이 덮어쓰지 않도록 순번으로 구분한다.
  const loadList = useCallback(async ({ beforeId = null } = {}) => {
    const seq = ++listSeq.current
    setList((current) => ({ ...current, loading: true, error: '' }))
    try {
      const page = await messageApi.conversations({ beforeId })
      if (seq !== listSeq.current || !aliveRef.current) return
      setList((current) => ({
        items: beforeId ? appendPage(current.items, page) : page.items,
        nextCursor: page.next_cursor,
        loading: false,
        loaded: true,
        error: '',
      }))
    } catch (error) {
      if (seq !== listSeq.current || !aliveRef.current) return
      setList((current) => ({ ...current, loading: false, error: messageErrorText(error, '대화 목록을 불러오지 못했습니다.') }))
    }
  }, [])

  const refreshList = useRef(null)
  if (refreshList.current == null) {
    refreshList.current = createThrottledLoader(() => loadList(), LIST_REFRESH_MIN_MS)
  }

  // 다른 화면의 스크롤 위치가 남으면 대화 화면 위쪽이 가려지므로 맨 위에서 시작한다.
  useEffect(() => {
    window.scrollTo(0, 0)
  }, [])

  useEffect(() => {
    aliveRef.current = true
    refreshList.current({ force: true })
    requestUnreadRefresh()
    return () => {
      aliveRef.current = false   // 화면을 떠난 뒤 도착한 응답은 버린다.
    }
  }, [])

  // 다른 대화방의 새 메시지는 창으로 돌아올 때 목록을 다시 받아 반영한다(열린 대화방만 주기 확인).
  useEffect(() => {
    const onVisible = () => {
      if (document.visibilityState === 'visible') refreshList.current()
    }
    window.addEventListener('focus', onVisible)
    document.addEventListener('visibilitychange', onVisible)
    return () => {
      window.removeEventListener('focus', onVisible)
      document.removeEventListener('visibilitychange', onVisible)
    }
  }, [])

  // 모바일에서 대화방 → 목록으로 돌아오면 최신 목록을 확인한다(최소 간격 안에서는 생략).
  useEffect(() => {
    if (view === 'list' && listRef.current.loaded) refreshList.current()
  }, [view])

  useEffect(() => {
    if (!notice) return undefined
    const timer = window.setTimeout(() => setNotice(''), 3000)
    return () => window.clearTimeout(timer)
  }, [notice])

  const onActivity = useCallback((id, { preview, last_message_at: lastAt, last_is_mine: lastIsMine }) => {
    const known = listRef.current.items.find((item) => item.id === id)
    if (!known) {
      // 목록 첫 페이지에 없는 대화방(새로 시작했거나 오래된 대화)에 새 메시지가 생기면 목록을 다시 받는다.
      if (listRef.current.loaded) refreshList.current({ force: true })
      return
    }
    if (known.last_message_at === lastAt) return
    setList((current) => ({
      ...current,
      items: updateConversation(current.items, id, {
        preview: previewText(preview, messagePolicy.previewLength),
        last_message_at: lastAt,
        last_is_mine: lastIsMine,
      }, { moveToTop: true }),
    }))
  }, [])

  const onRead = useCallback((id) => {
    setList((current) => ({ ...current, items: updateConversation(current.items, id, { unread_count: 0 }) }))
  }, [])

  const onBlocksChanged = useCallback(() => setBlocksVersion((value) => value + 1), [])
  const openConversation = useCallback((id) => navigate(`/messages/${id}`), [navigate])
  const backToList = useCallback(() => navigate('/messages'), [navigate])

  const activeSummary = list.items.find((item) => item.id === conversationId)

  return (
    <main className={`messages-page messages-view-${view}`} ref={pageRef}>
      <div className="messages-shell">
        <aside className="messages-sidebar" aria-label="대화 목록">
          <header className="messages-sidebar-head">
            <h1>쪽지</h1>
            <button type="button" className={`messages-blocks-link${view === 'blocks' ? ' active' : ''}`}
              onClick={() => navigate('/messages/blocks')}>
              차단 관리
            </button>
          </header>
          <p className="messages-sidebar-note">🔒 상대방은 익명으로만 표시돼요.</p>
          <ConversationList
            list={list}
            activeId={conversationId}
            onSelect={openConversation}
            onMore={() => loadList({ beforeId: list.nextCursor })}
            onRetry={() => loadList(list.items.length ? { beforeId: list.nextCursor } : {})}
          />
        </aside>

        <div className="messages-main">
          {view === 'room' && (
            <ChatRoom
              key={conversationId}
              conversationId={conversationId}
              initialUnread={list.loaded ? (activeSummary?.unread_count ?? null) : null}
              onActivity={onActivity}
              onRead={onRead}
              onBlocksChanged={onBlocksChanged}
              onBack={backToList}
              onNotice={setNotice}
            />
          )}
          {view === 'blocks' && (
            <BlockManager
              refreshKey={blocksVersion}
              onOpen={openConversation}
              onBack={backToList}
              onNotice={setNotice}
              onChanged={onBlocksChanged}
            />
          )}
          {view === 'list' && (
            <div className="messages-placeholder">
              <p>대화를 선택하면 메시지를 볼 수 있어요.</p>
            </div>
          )}
        </div>
      </div>
      {notice && <div className="success-toast" role="status">{notice}</div>}
    </main>
  )
}
