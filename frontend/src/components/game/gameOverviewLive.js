// One SSE connection per active browser tab, shared by rankings/stats/history.
// A full refetch every 30s also covers missed Pub/Sub messages and Redis outages.
export function createLiveFeed({ open, document, window, setTimer = setTimeout, clearTimer = clearTimeout }) {
  const listeners = new Set()
  let source = null
  let fallback = null
  let reconnect = null
  let stoppedForAuth = false
  const visible = () => document.visibilityState !== 'hidden'
  const notify = () => { if (visible()) for (const listener of listeners) listener() }
  const clear = timer => { if (timer !== null) clearTimer(timer) }
  function disconnect() {
    if (source) source.close()
    source = null
    clear(reconnect)
    reconnect = null
  }
  function connect() {
    if (!listeners.size || !visible() || source || stoppedForAuth) return
    let candidate
    try { candidate = open() } catch { scheduleReconnect(); return }
    source = candidate
    candidate.addEventListener('refresh', () => { if (source === candidate) notify() })
    candidate.addEventListener('auth-expired', () => {
      if (source !== candidate) return
      stoppedForAuth = true
      disconnect()
      notify() // Existing authenticated GETs clear stale data on a 401.
    })
    const failed = () => {
      if (source !== candidate) return
      disconnect()
      scheduleReconnect()
    }
    candidate.addEventListener('unavailable', failed)
    candidate.onerror = failed
  }
  function scheduleReconnect() {
    if (!listeners.size || !visible() || stoppedForAuth || reconnect !== null) return
    reconnect = setTimer(() => { reconnect = null; connect() }, 15000)
  }
  function scheduleFallback() {
    clear(fallback)
    fallback = null
    if (!listeners.size || !visible()) return
    fallback = setTimer(() => { fallback = null; notify(); scheduleFallback() }, 30000)
  }
  function visibility() {
    if (!visible()) {
      disconnect()
      clear(fallback); fallback = null
      return
    }
    notify()
    connect()
    scheduleFallback()
  }
  function online() {
    if (!visible()) return
    notify()
    connect()
  }
  return {
    subscribe(listener) {
      listeners.add(listener)
      if (listeners.size === 1) {
        stoppedForAuth = false
        document.addEventListener('visibilitychange', visibility)
        window.addEventListener('online', online)
        connect(); scheduleFallback()
      }
      return () => {
        listeners.delete(listener)
        if (listeners.size) return
        disconnect()
        clear(fallback); fallback = null
        document.removeEventListener('visibilitychange', visibility)
        window.removeEventListener('online', online)
      }
    },
  }
}

// Never overlap the same request. Events during a fetch become one trailing fetch.
// Keep a minimum gap for busy leaderboards; manual retries bypass the gap.
export function createRefreshGate(run, { now = Date.now, setTimer = setTimeout, clearTimer = clearTimeout, gap = 3000 } = {}) {
  let active = true, running = false, queued = false, timer = null, lastStart = -Infinity
  function refresh(force = false) {
    if (!active) return
    if (running) { queued = true; return }
    if (timer !== null) { clearTimer(timer); timer = null }
    const delay = force ? 0 : Math.max(0, gap - (now() - lastStart))
    if (delay) { timer = setTimer(() => { timer = null; refresh() }, delay); return }
    running = true
    queued = false
    lastStart = now()
    Promise.resolve().then(() => active && run()).catch(() => {}).finally(() => {
      running = false
      if (active && queued) refresh()
    })
  }
  return { refresh, stop() { active = false; queued = false; if (timer !== null) clearTimer(timer) } }
}

// Share the authenticated SSE connection across the dashboard and opening event.
let sharedFeed
export function sharedLiveFeed(options) {
  if (!sharedFeed) sharedFeed = createLiveFeed(options)
  return sharedFeed
}
