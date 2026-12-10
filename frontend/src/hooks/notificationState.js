// Member-scoped, memory-only state. All async writes are fenced by lifecycle and request identity.
const EMPTY_COUNTS = Object.freeze({ total: 0, comment: 0, like: 0 })
const initial = () => ({
  open: false, category: 'comment', items: [], nextCursor: null,
  counts: EMPTY_COUNTS, loading: false, loadingMore: false, countLoading: false,
  mutating: false, listError: '', countError: '', mutationError: '', sessionExpired: false,
})
const message = (error, fallback) => error?.message || fallback
const validId = id => Number.isSafeInteger(id) && id > 0

function pageData(data, category) {
  if (!Array.isArray(data?.items) || (data.next_cursor !== null &&
    (typeof data.next_cursor !== 'string' || !data.next_cursor || data.next_cursor.length > 160))) {
    throw new Error('알림 목록 응답 형식이 올바르지 않습니다.')
  }
  if (data.items.some(item => !validId(item?.notification_id) || item.category !== category ||
    typeof item.is_read !== 'boolean')) throw new Error('알림 목록 응답 형식이 올바르지 않습니다.')
  return data
}

function mergeItems(previous, incoming) {
  const byId = new Map(previous.map(item => [item.notification_id, item]))
  for (const item of incoming) byId.set(item.notification_id, item)
  return [...byId.values()]
}

export function createNotificationState(api) {
  let state = initial()
  let active = false
  let generation = 0
  const listeners = new Set()
  const requests = { list: null, count: null, mutation: null }
  const publish = patch => {
    state = { ...state, ...patch }
    for (const listener of listeners) listener()
  }
  const cancel = slot => {
    const previous = requests[slot]
    requests[slot] = null
    previous?.controller.abort()
  }
  const begin = slot => {
    cancel(slot)
    const token = { generation, controller: new AbortController() }
    requests[slot] = token
    return token
  }
  const current = (slot, token) => active && generation === token.generation && requests[slot] === token
  const available = () => active && !state.sessionExpired
  const expire = () => {
    generation++
    for (const slot of Object.keys(requests)) cancel(slot)
    publish({ ...initial(), sessionExpired: true, countError: '로그인이 만료되었습니다.' })
  }

  async function refreshCounts() {
    if (!available() || requests.count || state.mutating) return
    const token = begin('count')
    publish({ countLoading: true, countError: '' })
    try {
      const data = await api.getUnreadCounts({ signal: token.controller.signal })
      if (!current('count', token)) return
      if (!['total', 'comment', 'like'].every(k => Number.isSafeInteger(data?.[k]) && data[k] >= 0) ||
        data.total !== data.comment + data.like) throw new Error('알림 개수 응답 형식이 올바르지 않습니다.')
      publish({ counts: { total: data.total, comment: data.comment, like: data.like } })
    } catch (error) {
      if (!current('count', token)) return
      if (error?.status === 401) expire()
      else if (error?.name !== 'AbortError') publish({ countError: message(error, '알림 개수를 불러오지 못했습니다.') })
    } finally {
      if (current('count', token)) { requests.count = null; publish({ countLoading: false }) }
    }
  }

  async function fetchPage(append = false) {
    if (!available() || !state.open || state.mutating || requests.list || (append && !state.nextCursor)) return
    const category = state.category
    const cursor = append ? state.nextCursor : null
    const token = begin('list')
    publish({ loading: !append, loadingMore: append, listError: '' })
    try {
      const response = await api.getNotifications({ category, cursor, signal: token.controller.signal })
      if (!current('list', token)) return
      const data = pageData(response, category)
      if (append && cursor === data.next_cursor) throw new Error('다음 알림 페이지를 불러올 수 없습니다.')
      publish({ items: mergeItems(append ? state.items : [], data.items), nextCursor: data.next_cursor })
    } catch (error) {
      if (!current('list', token)) return
      if (error?.status === 401) expire()
      else if (error?.name !== 'AbortError') publish({ listError: message(error, '알림을 불러오지 못했습니다.') })
    } finally {
      if (current('list', token)) { requests.list = null; publish({ loading: false, loadingMore: false }) }
    }
  }

  function close() {
    cancel('list')
    publish({ open: false, items: [], nextCursor: null, listError: '', loading: false, loadingMore: false, mutationError: '' })
  }
  function open() {
    if (!available() || state.open) return
    publish({ open: true, items: [], nextCursor: null, listError: '', mutationError: '' })
    return Promise.all([refreshCounts(), fetchPage()])
  }
  function setCategory(category) {
    if (!['comment', 'like'].includes(category)) throw new RangeError('올바르지 않은 알림 탭입니다.')
    if (!available() || !state.open || state.mutating || state.category === category) return
    cancel('list')
    publish({ category, items: [], nextCursor: null, listError: '', mutationError: '', loading: false, loadingMore: false })
    return fetchPage()
  }
  function refresh() {
    if (!available() || state.mutating) return
    // Preserve loaded pages on a background refresh; only the unread count is polled.
    return refreshCounts()
  }
  async function mutate(id = null) {
    if (!available() || state.mutating || !state.open) return false
    if (id !== null && !validId(id)) throw new RangeError('올바르지 않은 알림 ID입니다.')
    const token = begin('mutation')
    cancel('list'); cancel('count')
    publish({ mutating: true, loading: false, loadingMore: false, countLoading: false, mutationError: '' })
    let success = false
    try {
      const options = { signal: token.controller.signal }
      if (id === null) await api.markAllNotificationsRead(options)
      else await api.markNotificationRead(id, options)
      if (!current('mutation', token)) return false
      publish({ items: state.items.map(item => id === null || item.notification_id === id ? { ...item, is_read: true } : item) })
      success = true
    } catch (error) {
      if (!current('mutation', token)) return false
      if (error?.status === 401) expire()
      else if (error?.name !== 'AbortError') publish({ mutationError: message(error, '읽음 처리에 실패했습니다.') })
    } finally {
      if (current('mutation', token)) {
        requests.mutation = null
        publish({ mutating: false })
        // Refresh from server, including after an ambiguous network failure.
        await Promise.all([refreshCounts(), fetchPage()])
      }
    }
    return active && generation === token.generation && success
  }
  return {
    getSnapshot: () => state,
    subscribe(listener) { listeners.add(listener); return () => listeners.delete(listener) },
    start() { if (!active) { active = true; generation++; return refreshCounts() } },
    stop() {
      active = false; generation++
      for (const slot of Object.keys(requests)) cancel(slot)
      publish(initial())
    },
    open, close, setCategory, refresh,
    retryList: () => fetchPage(), loadMore: () => fetchPage(true),
    markRead: id => mutate(id), markAllRead: () => mutate(),
  }
}
