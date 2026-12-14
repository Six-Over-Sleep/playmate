import assert from 'node:assert/strict'
import { test } from 'node:test'
import { notificationPath, notificationBadge, notificationTime } from './notificationPresentation.js'

test('post and comment targets use only internal board paths', () => {
  assert.equal(notificationPath({ board_id: 2, post_id: 25, comment_id: null }), '/board/2/posts/25')
  assert.equal(notificationPath({ board_id: 2, post_id: 25, comment_id: 101 }), '/board/2/posts/25#comment-101')
})
test('invalid target ids cannot produce a route', () => {
  for (const item of [null, { board_id: 'https://bad.test', post_id: 1 }, { board_id: 1, post_id: 0 }, { board_id: 1, post_id: 2, comment_id: '../x' }, { board_id: 1, post_id: Number.MAX_SAFE_INTEGER + 1 }]) assert.equal(notificationPath(item), null)
})
test('badge suppresses zero and caps large counts', () => {
  for (const n of [0, -1, NaN, '5']) assert.equal(notificationBadge(n), '')
  assert.equal(notificationBadge(1), '1'); assert.equal(notificationBadge(99), '99'); assert.equal(notificationBadge(100), '99+')
})
test('relative time is stable and handles invalid and future dates', () => {
  const now = Date.parse('2026-12-10T02:00:00Z')
  assert.equal(notificationTime('2026-12-10T02:01:00Z', now), '방금 전')
  assert.equal(notificationTime('2026-12-10T01:45:00Z', now), '15분 전')
  assert.equal(notificationTime('2026-12-10T00:00:00Z', now), '2시간 전')
  assert.equal(notificationTime('2026-12-08T02:00:00Z', now), '2일 전')
  assert.equal(notificationTime('bad', now), '')
  assert.match(notificationTime('2026-11-30T23:00:00Z', now), /2026.*12.*1/)
})
