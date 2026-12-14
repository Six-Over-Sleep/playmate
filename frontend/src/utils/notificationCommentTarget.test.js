import assert from 'node:assert/strict'
import { test } from 'node:test'
import { commentTargetId, resolveCommentTarget, notificationRouteDecision } from './notificationCommentTarget.js'

const path = '/board/2/posts/25'
test('canonical comment hash resolves on the matching board and post only', () => {
  assert.equal(commentTargetId(path, '#comment-101', 2, 25), 101)
  assert.equal(commentTargetId(path, '#comment-101', 3, 25), null)
  assert.equal(commentTargetId(path, '#comment-101', 2, 26), null)
})
test('post-only and malformed fragments never select a comment', () => {
  for (const hash of ['', '#comment-0', '#comment--1', '#comment-01', '#comment-1.2', '#comment-1%20', '#comment-1/foo', '#comment-9007199254740992']) {
    assert.equal(commentTargetId(path, hash, 2, 25), null)
  }
})
test('safe upper bound and invalid post identifiers', () => {
  assert.equal(commentTargetId(path, '#comment-9007199254740991', 2, 25), Number.MAX_SAFE_INTEGER)
  assert.equal(commentTargetId(path, '#comment-101', '2', 25), null)
})
test('top level comments and replies resolve by exact ID', () => {
  const rows = [{ id: 101 }, { id: 102, parent_comment_id: 101 }]
  assert.equal(resolveCommentTarget(101, rows), 'found')
  assert.equal(resolveCommentTarget(102, rows), 'found')
  assert.equal(resolveCommentTarget(null, rows), 'none')
})
test('deleted placeholders and absent comments use fallback', () => {
  assert.equal(resolveCommentTarget(101, [{ id: 101, is_deleted: true }]), 'missing')
  assert.equal(resolveCommentTarget(101, [{ id: 102 }]), 'missing')
  assert.equal(resolveCommentTarget(101, []), 'missing')
})

const route = { boardId: 2, postId: 25 }
const loc = (key, hash = '', state = null) => ({ pathname: path, key, hash, state })
test('notification navigation reloads the same post for new and repeated comment targets', () => {
  assert.deepEqual(notificationRouteDecision(loc('a', '#comment-101'), route, path, null, false), { reload: true, key: 'a' })
  assert.deepEqual(notificationRouteDecision(loc('b', '#comment-101'), route, path, 'a', false), { reload: true, key: 'b' })
  assert.deepEqual(notificationRouteDecision(loc('b', '#comment-101'), route, path, 'b', false), { reload: false, key: 'b' })
})
test('post-only notification reloads, ordinary same-post navigation does not', () => {
  assert.deepEqual(notificationRouteDecision(loc('c', '', { notificationTarget: true }), route, path, null, false), { reload: true, key: 'c' })
  assert.deepEqual(notificationRouteDecision(loc('d'), route, path, 'c', false), { reload: false, key: null })
  assert.deepEqual(notificationRouteDecision(loc('e', '#comment-0'), route, path, null, false), { reload: false, key: null })
})
test('notification navigation waits for a pending board mutation', () => {
  const location = loc('e', '#comment-101')
  assert.deepEqual(notificationRouteDecision(location, route, path, 'd', true), { reload: false, key: 'd' })
  assert.deepEqual(notificationRouteDecision(location, route, path, 'd', false), { reload: true, key: 'e' })
})
test('normal board changes retain pathname-based navigation', () => {
  assert.deepEqual(notificationRouteDecision(loc('f'), route, '/board/2', 'e', false), { reload: true, key: null })
  assert.deepEqual(notificationRouteDecision(loc('f', '#comment-101'), { boardId: 3, postId: 25 }, path, null, false), { reload: false, key: null })
})
