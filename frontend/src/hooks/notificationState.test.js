import assert from 'node:assert/strict'
import { test } from 'node:test'
import { createNotificationState } from './notificationState.js'

const deferred = () => {
  let resolve, reject
  const promise = new Promise((yes, no) => { resolve = yes; reject = no })
  return { promise, resolve, reject }
}
const item = (id, category = 'comment', is_read = false) => ({ notification_id: id, category, is_read })
const page = (items = [], next_cursor = null) => ({ items, next_cursor })
const counts = (comment = 2, like = 1) => ({ total: comment + like, comment, like })
const error = status => Object.assign(new Error(`HTTP ${status}`), { status })
function setup(overrides = {}) {
  const calls = []
  const api = {
    getUnreadCounts: async options => { calls.push(['count', options]); return counts() },
    getNotifications: async options => { calls.push(['list', options]); return page([item(1, options.category)]) },
    markNotificationRead: async (id, options) => { calls.push(['read', id, options]); return { notification_id: id, is_read: true } },
    markAllNotificationsRead: async options => { calls.push(['all', options]); return { updated_count: 1 } },
    ...overrides,
  }
  const store = createNotificationState(api)
  return { store, calls, snapshot: store.getSnapshot }
}

test('inactive store does not issue requests; start reads only badge', async () => {
  const { store, calls, snapshot } = setup()
  await store.open(); await store.refresh(); assert.equal(calls.length, 0)
  await store.start(); assert.deepEqual(calls.map(c => c[0]), ['count'])
  assert.deepEqual(snapshot().counts, counts())
})
test('opening loads comment tab; switching loads only selected category', async () => {
  const { store, calls, snapshot } = setup()
  await store.start(); await store.open(); await store.setCategory('like')
  assert.equal(snapshot().category, 'like'); assert.equal(snapshot().items[0].category, 'like')
  assert.deepEqual(calls.filter(c => c[0] === 'list').map(c => c[1].category), ['comment', 'like'])
})
test('late comment response cannot replace like tab even if transport ignores abort', async () => {
  const old = deferred(); let signal
  const { store, snapshot } = setup({ getNotifications: options => {
    if (options.category === 'comment') { signal = options.signal; return old.promise }
    return Promise.resolve(page([item(2, 'like')]))
  } })
  await store.start(); const opening = store.open(); await store.setCategory('like')
  assert.equal(signal.aborted, true); old.resolve(page([item(1)])); await opening
  assert.deepEqual(snapshot().items, [item(2, 'like')]); assert.equal(snapshot().loading, false)
})
test('closing aborts list and removes stale items', async () => {
  const old = deferred(); let signal
  const { store, snapshot } = setup({ getNotifications: options => { signal = options.signal; return old.promise } })
  await store.start(); const opening = store.open(); store.close(); old.resolve(page([item(1)])); await opening
  assert.equal(signal.aborted, true); assert.equal(snapshot().open, false); assert.deepEqual(snapshot().items, [])
})
test('stop clears private state and prevents late responses after restart', async () => {
  const old = deferred(); let n = 0; let signal
  const { store, snapshot } = setup({ getUnreadCounts: options => { if (++n === 1) { signal = options.signal; return old.promise } return Promise.resolve(counts(0, 1)) } })
  const first = store.start(); store.stop(); await store.start(); old.resolve(counts(9, 9)); await first
  assert.equal(signal.aborted, true); assert.deepEqual(snapshot().counts, counts(0, 1))
  store.stop(); assert.deepEqual(snapshot().counts, counts(0, 0)); assert.deepEqual(snapshot().items, [])
})
test('polling is single-flight and does not load list', async () => {
  const wait = deferred(); let n = 0
  const { store, calls } = setup({ getUnreadCounts: () => { n++; return wait.promise } })
  const a = store.start(); await store.refresh(); await store.refresh(); assert.equal(n, 1)
  wait.resolve(counts()); await a; assert.equal(calls.length, 0)
})
test('pagination merges duplicates and ends at null cursor', async () => {
  let n = 0
  const { store, snapshot } = setup({ getNotifications: async () => ++n === 1 ? page([item(1), item(2)], 'next') : page([item(2), item(3)]) })
  await store.start(); await store.open(); await store.loadMore(); await store.loadMore()
  assert.deepEqual(snapshot().items.map(i => i.notification_id), [1, 2, 3]); assert.equal(n, 2)
})
test('failed more request preserves previous items and cursor for retry', async () => {
  let n = 0
  const { store, snapshot } = setup({ getNotifications: async () => { if (++n === 1) return page([item(1)], 'next'); if (n === 2) throw error(503); return page([item(2)]) } })
  await store.start(); await store.open(); await store.loadMore()
  assert.equal(snapshot().listError, 'HTTP 503'); assert.equal(snapshot().nextCursor, 'next')
  await store.loadMore(); assert.deepEqual(snapshot().items.map(i => i.notification_id), [1, 2]); assert.equal(snapshot().listError, '')
})
test('invalid list or counts response is rejected', async () => {
  const { store, snapshot } = setup({ getUnreadCounts: async () => counts(-1, 2), getNotifications: async () => page([item(2, 'like')]) })
  await store.start(); await store.open(); assert.ok(snapshot().countError); assert.ok(snapshot().listError); assert.deepEqual(snapshot().items, [])
})
test('expired session removes private data and stops subsequent requests', async () => {
  let n = 0
  const { store, snapshot } = setup({ getUnreadCounts: async () => { if (++n >= 3) throw error(401); return counts() } })
  await store.start(); await store.open(); await store.refresh(); await store.refresh()
  assert.equal(snapshot().sessionExpired, true); assert.equal(snapshot().open, false); assert.deepEqual(snapshot().items, []); assert.deepEqual(snapshot().counts, counts(0, 0)); assert.equal(n, 3)
})
test('read one refreshes counts and list from server after mutation', async () => {
  let read = false
  const { store, snapshot } = setup({ markNotificationRead: async id => { assert.equal(id, 1); read = true }, getUnreadCounts: async () => read ? counts(0, 1) : counts(), getNotifications: async () => page([item(1, 'comment', read)]) })
  await store.start(); await store.open(); assert.equal(await store.markRead(1), true)
  assert.equal(snapshot().items[0].is_read, true); assert.deepEqual(snapshot().counts, counts(0, 1)); assert.equal(snapshot().mutating, false)
})
test('read all is serialized and invalidates pending counts', async () => {
  const pending = deferred(), mutation = deferred(); let n = 0, signal, writes = 0
  const { store, snapshot } = setup({ getUnreadCounts: options => { if (++n === 2) { signal = options.signal; return pending.promise } return Promise.resolve(n === 1 ? counts() : counts(0, 0)) }, markAllNotificationsRead: () => { writes++; return mutation.promise } })
  await store.start(); const opening = store.open(); const saving = store.markAllRead(); assert.equal(await store.markAllRead(), false)
  assert.equal(signal.aborted, true); mutation.resolve({ updated_count: 1 }); await saving; pending.resolve(counts(9, 9)); await opening
  assert.equal(writes, 1); assert.deepEqual(snapshot().counts, counts(0, 0))
})
test('failed read does not report success and reloads authoritative state', async () => {
  const { store, snapshot } = setup({ markNotificationRead: async () => { throw error(404) } })
  await store.start(); await store.open(); assert.equal(await store.markRead(1), false)
  assert.equal(snapshot().mutationError, 'HTTP 404'); assert.equal(snapshot().items[0].is_read, false)
})
test('logout during pending mutation discards its completion', async () => {
  const wait = deferred(); let signal
  const { store, snapshot } = setup({ markNotificationRead: (_id, options) => { signal = options.signal; return wait.promise } })
  await store.start(); await store.open(); const saving = store.markRead(1); store.stop(); wait.resolve({ is_read: true })
  assert.equal(await saving, false); assert.equal(signal.aborted, true); assert.deepEqual(snapshot().items, [])
})
test('subscribe and unsubscribe observe changes only while subscribed', async () => {
  const { store } = setup(); let updates = 0
  const unsubscribe = store.subscribe(() => updates++)
  await store.start(); assert.ok(updates > 0); unsubscribe(); const before = updates; await store.open(); assert.equal(updates, before)
})
