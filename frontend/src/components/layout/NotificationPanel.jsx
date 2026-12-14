import { useEffect, useId, useRef, useState } from 'react'
import { useLocation, useNavigate } from 'react-router-dom'
import { useNotifications } from '../../hooks/useNotifications.js'
import { notificationBadge, notificationPath, notificationTime } from '../../utils/notificationPresentation.js'
import '../../styles/notification.css'

function NotificationIcon({ kind = 'bell' }) {
  return <svg aria-hidden="true" focusable="false" viewBox="0 0 24 24" width="22" height="22" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
    {kind === 'bell' ? <><path d="M18 8a6 6 0 0 0-12 0c0 7-3 9-3 9h18s-3-2-3-9" /><path d="M10 21h4" /></> : kind === 'like' ? <path d="M20.8 4.6a5.5 5.5 0 0 0-7.8 0L12 5.7l-1.1-1.1a5.5 5.5 0 0 0-7.8 7.8L12 21l8.8-8.6a5.5 5.5 0 0 0 0-7.8Z" /> : <path d="M20 11.5a8 8 0 0 1-8 8 8.5 8.5 0 0 1-3.6-.8L4 20l1.3-4.4A8 8 0 1 1 20 11.5Z" />}
  </svg>
}

export default function NotificationPanel({ memberId, profileOpen, onOpening }) {
  const notifications = useNotifications(memberId)
  const { open, category, counts, items, loading, loadingMore, mutating, countError, listError, mutationError, sessionExpired, nextCursor, closePanel } = notifications
  const navigate = useNavigate()
  const location = useLocation()
  const panelId = useId()
  const root = useRef(null)
  const trigger = useRef(null)
  const selection = useRef(0)
  const [targetError, setTargetError] = useState('')

  const close = () => { selection.current++; setTargetError(''); closePanel() }

  // A closed panel or a different route must never trigger delayed navigation.
  useEffect(() => {
    selection.current++
    closePanel()
    setTargetError('')
  }, [location.key, closePanel])
  useEffect(() => {
    if (profileOpen) { selection.current++; closePanel(); setTargetError('') }
  }, [profileOpen, closePanel])
  useEffect(() => () => { selection.current++ }, [])

  useEffect(() => {
    if (!open) return undefined
    const outside = event => {
      if (root.current && !root.current.contains(event.target)) {
        selection.current++; setTargetError(''); closePanel()
      }
    }
    const escape = event => {
      if (event.key === 'Escape') {
        event.preventDefault(); selection.current++; setTargetError(''); closePanel(); trigger.current?.focus()
      }
    }
    document.addEventListener('pointerdown', outside)
    document.addEventListener('keydown', escape)
    return () => {
      document.removeEventListener('pointerdown', outside)
      document.removeEventListener('keydown', escape)
    }
  }, [open, closePanel])

  const toggle = () => {
    if (open) { close(); return }
    onOpening?.(); setTargetError(''); void notifications.openPanel()
  }
  const selectItem = async item => {
    if (mutating) return
    const path = notificationPath(item)
    if (!path) { setTargetError('게시글 위치를 확인할 수 없습니다.'); return }
    const version = ++selection.current
    setTargetError('')
    if (!item.is_read && !(await notifications.markRead(item.notification_id))) return
    if (version !== selection.current) return
    close(); navigate(path, { state: { notificationTarget: true } })
  }
  if (memberId == null) return null
  const badge = notificationBadge(counts.total)
  return (
    <div className="pm-notification" ref={root}>
      <button type="button" className="pm-notification-trigger" ref={trigger}
        aria-label={sessionExpired ? '알림 (로그인 만료)' : `알림, 미확인 ${counts.total}개`}
        aria-expanded={open} aria-controls={open ? panelId : undefined}
        title={sessionExpired ? '다시 로그인해 주세요.' : countError || '알림'} disabled={sessionExpired} onClick={toggle}>
        <NotificationIcon />
        {badge && <span className="pm-notification-badge" aria-hidden="true">{badge}</span>}
      </button>
      {open && <section className="pm-notification-panel" id={panelId} aria-label="알림 목록">
        <div className="pm-notification-heading">
          <h2>알림</h2>
          <div className="pm-notification-actions">
            <button type="button" disabled={mutating || (!counts.total && !countError)} onClick={() => { setTargetError(''); void notifications.markAllRead() }}>모두 읽음</button>
            <button type="button" aria-label="알림 닫기" onClick={() => { close(); trigger.current?.focus() }}>×</button>
          </div>
        </div>
        <div className="pm-notification-tabs" role="group" aria-label="알림 종류">
          {[['comment', '댓글'], ['like', '좋아요']].map(([key, label]) => <button key={key} type="button"
            aria-pressed={category === key} disabled={mutating} onClick={() => { setTargetError(''); void notifications.setCategory(key) }}>
            <NotificationIcon kind={key} /> {label} <span>{notificationBadge(counts[key]) || '0'}</span>
          </button>)}
        </div>
        {countError && <div className="pm-notification-error" role="alert">알림 개수를 불러오지 못했습니다. <button type="button" onClick={() => void notifications.refreshCounts()} disabled={mutating}>다시 조회</button></div>}
        {(mutationError || targetError) && <p className="pm-notification-error" role="alert">{targetError || mutationError}</p>}
        <div className="pm-notification-list" aria-busy={loading || loadingMore || mutating}>
          {loading && <p className="pm-notification-empty" role="status">알림을 불러오는 중...</p>}
          {!loading && !listError && items.length === 0 && <p className="pm-notification-empty">{category === 'comment' ? '새로운 댓글 알림이 없습니다.' : '새로운 좋아요 알림이 없습니다.'}</p>}
          {!loading && items.length > 0 && <ul>
            {items.map(item => <li key={item.notification_id}>
              <button type="button" className={`pm-notification-item${item.is_read ? '' : ' is-unread'}`} disabled={mutating} onClick={() => void selectItem(item)}>
                <span className="pm-notification-item-icon"><NotificationIcon kind={category} /></span>
                <span className="pm-notification-copy">
                  <strong>{typeof item.message === 'string' ? item.message : '새 알림'}</strong>
                  {typeof item.preview_text === 'string' && item.preview_text && <span className="pm-notification-preview">{item.preview_text}</span>}
                  <span className="pm-notification-meta">{typeof item.post_title === 'string' && item.post_title} {notificationTime(item.created_at)}</span>
                </span>
                {!item.is_read && <span className="pm-notification-dot" aria-label="미확인" />}
              </button>
            </li>)}
          </ul>}
          {listError && <div className="pm-notification-error" role="alert">알림을 불러오지 못했습니다. <button type="button" disabled={mutating || loadingMore} onClick={() => void (items.length && nextCursor ? notifications.loadMore() : notifications.retryList())}>다시 시도</button></div>}
          {!loading && !listError && nextCursor && <button type="button" className="pm-notification-more" disabled={loadingMore || mutating} onClick={() => void notifications.loadMore()}>{loadingMore ? '불러오는 중...' : '더 보기'}</button>}
        </div>
      </section>}
    </div>
  )
}
