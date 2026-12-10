import { useEffect, useMemo, useSyncExternalStore } from 'react'
import * as api from '../services/notificationApi.js'
import { createNotificationState } from './notificationState.js'

const POLL_MS = 60_000

export function useNotifications(memberId) {
  // No cache survives a member change. Old stores are stopped in effect cleanup.
  const store = useMemo(() => createNotificationState(api), [memberId])
  const state = useSyncExternalStore(store.subscribe, store.getSnapshot, store.getSnapshot)

  useEffect(() => {
    if (memberId == null) return undefined
    void store.start()
    const refreshVisible = () => {
      if (document.visibilityState === 'visible') void store.refresh()
    }
    const interval = window.setInterval(refreshVisible, POLL_MS)
    window.addEventListener('focus', refreshVisible)
    document.addEventListener('visibilitychange', refreshVisible)
    return () => {
      window.clearInterval(interval)
      window.removeEventListener('focus', refreshVisible)
      document.removeEventListener('visibilitychange', refreshVisible)
      store.stop()
    }
  }, [store, memberId])

  return { ...state, openPanel: store.open, closePanel: store.close,
    setCategory: store.setCategory, refreshCounts: store.refresh,
    retryList: store.retryList, loadMore: store.loadMore,
    markRead: store.markRead, markAllRead: store.markAllRead }
}
