import assert from 'node:assert/strict'
import { test } from 'node:test'
import { createNotificationApi } from './notificationApiCore.js'

function setup(result = { items: [], next_cursor: null }) {
  const calls = []
  const api = createNotificationApi(async (path, options) => {
    calls.push({ path, options })
    return result
  })
  return { api, calls }
}

test('default list uses existing API prefix contract and session', async () => {
  const { api, calls } = setup()
  assert.deepEqual(await api.getNotifications(), { items: [], next_cursor: null })
  assert.equal(calls[0].path, '/notifications?category=all&limit=20')
  assert.equal(calls[0].options.credentials, 'include')
  assert.equal(calls[0].options.cache, 'no-store')
})

test('comment and like categories use separate queries', async () => {
  const { api, calls } = setup()
  await api.getNotifications({ category: 'comment' })
  await api.getNotifications({ category: 'like', limit: 50 })
  assert.deepEqual(calls.map(c => c.path), ['/notifications?category=comment&limit=20', '/notifications?category=like&limit=50'])
})

test('opaque cursor is encoded without adding query parameters', async () => {
  const { api, calls } = setup()
  const cursor = 'a+b/c==&member_id=42'
  await api.getNotifications({ cursor })
  const params = new URL(calls[0].path, 'http://test').searchParams
  assert.equal(params.get('cursor'), cursor)
  assert.equal(params.has('member_id'), false)
})

test('invalid filters are rejected before network requests', async () => {
  const { api, calls } = setup()
  for (const input of [{ category: 'DM_MESSAGE' }, { limit: 0 }, { limit: 51 }, { limit: 1.5 }, { limit: '20' }, { cursor: '' }, { cursor: 'a'.repeat(161) }, { cursor: 123 }]) {
    await assert.rejects(api.getNotifications(input), RangeError)
  }
  assert.equal(calls.length, 0)
})

test('unread count response is not cached or shared', async () => {
  const counts = { total: 5, comment: 3, like: 2 }
  const { api, calls } = setup(counts)
  assert.deepEqual(await api.getUnreadCounts(), counts)
  await api.getUnreadCounts()
  assert.equal(calls.length, 2)
  assert.ok(calls.every(c => c.path === '/notifications/unread-count' && c.options.cache === 'no-store'))
})

test('read one uses PATCH without a body or recipient ID', async () => {
  const { api, calls } = setup({ notification_id: 9, is_read: true })
  assert.deepEqual(await api.markNotificationRead(9), { notification_id: 9, is_read: true })
  assert.equal(calls[0].path, '/notifications/9/read')
  assert.equal(calls[0].options.method, 'PATCH')
  assert.equal(calls[0].options.body, undefined)
  assert.equal(calls[0].options.credentials, 'include')
})

test('invalid and unsafe numeric IDs cannot trigger mutations', async () => {
  const { api, calls } = setup()
  for (const id of [0, -1, 1.2, NaN, Infinity, Number.MAX_SAFE_INTEGER + 1, '1/read-all', null]) {
    await assert.rejects(api.markNotificationRead(id), RangeError)
  }
  assert.equal(calls.length, 0)
})

test('read all uses PATCH without category or request body', async () => {
  const { api, calls } = setup({ updated_count: 5 })
  assert.deepEqual(await api.markAllNotificationsRead(), { updated_count: 5 })
  assert.equal(calls[0].path, '/notifications/read-all')
  assert.equal(calls[0].options.method, 'PATCH')
  assert.equal(calls[0].options.body, undefined)
})

test('all four endpoints forward AbortSignal', async () => {
  const { api, calls } = setup()
  const { signal } = new AbortController()
  await api.getNotifications({ signal })
  await api.getUnreadCounts({ signal })
  await api.markNotificationRead(1, { signal })
  await api.markAllNotificationsRead({ signal })
  assert.equal(calls.length, 4)
  assert.ok(calls.every(c => c.options.signal === signal))
})

test('HTTP errors and AbortError preserve identity for the caller', async () => {
  for (const error of [Object.assign(new Error('unauthorized'), { status: 401 }), Object.assign(new Error('missing'), { status: 404 }), new DOMException('Aborted', 'AbortError')]) {
    const api = createNotificationApi(async () => { throw error })
    await assert.rejects(api.getNotifications(), e => e === error)
  }
})
