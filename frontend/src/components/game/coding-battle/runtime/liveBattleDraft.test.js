import test from 'node:test'
import assert from 'node:assert/strict'

import {
  draftKey,
  loadDraft,
  saveDraft,
  removeDraft,
  clearDrafts,
  connectionLabel,
} from './liveBattleDraft.js'

function createStorage() {
  const data = new Map()

  return {
    get length() { return data.size },
    key: i => [...data.keys()][i] ?? null,
    getItem: key => data.get(key) ?? null,
    setItem: (key, value) => data.set(key, value),
    removeItem: key => data.delete(key),
  }
}

test('draft survives component recreation', () => {
  const storage = createStorage()

  assert.equal(saveDraft('1', '500', 'print(1)', storage), true)
  assert.equal(loadDraft('1', '500', storage).code, 'print(1)')
})

test('member drafts are isolated', () => {
  const storage = createStorage()

  saveDraft('1', '500', 'print(1)', storage)

  assert.equal(loadDraft('2', '500', storage).code, null)
})

test('match drafts are isolated', () => {
  const storage = createStorage()

  saveDraft('1', '500', 'print(1)', storage)

  assert.equal(loadDraft('1', '501', storage).code, null)
})

test('empty code is preserved', () => {
  const storage = createStorage()

  saveDraft('1', '500', '', storage)

  assert.equal(loadDraft('1', '500', storage).code, '')
})

test('finished match draft is removed', () => {
  const storage = createStorage()

  saveDraft('1', '500', 'print(1)', storage)
  removeDraft('1', '500', storage)

  assert.equal(loadDraft('1', '500', storage).code, null)
})

test('logout cleanup preserves other app storage', () => {
  const storage = createStorage()

  storage.setItem('playmate-section', 'growth')

  saveDraft('1', '500', 'print(1)', storage)
  saveDraft('2', '501', 'print(2)', storage)

  assert.equal(clearDrafts(storage), true)
  assert.equal(storage.length, 1)
  assert.equal(storage.getItem('playmate-section'), 'growth')
})

test('storage quota errors do not crash the editor', () => {
  const storage = createStorage()

  storage.setItem = () => {
    throw new Error('Quota exceeded')
  }

  assert.equal(saveDraft('1', '500', 'print(1)', storage), false)
})

test('unavailable storage is handled', () => {
  assert.equal(loadDraft('1', '500', null).available, false)
  assert.equal(saveDraft('1', '500', 'print(1)', null), false)
})

test('invalid JSON is ignored', () => {
  const storage = createStorage()

  storage.setItem(draftKey('1', '500'), 'invalid JSON')

  assert.equal(loadDraft('1', '500', storage).code, null)
})

test('unsupported draft version is ignored', () => {
  const storage = createStorage()

  storage.setItem(
    draftKey('1', '500'),
    JSON.stringify({ version: 999, code: 'print(1)' }),
  )

  assert.equal(loadDraft('1', '500', storage).code, null)
})

test('oversized code is rejected', () => {
  const storage = createStorage()

  assert.equal(saveDraft('1', '500', 'x'.repeat(30001), storage), false)
})

test('invalid identifiers are rejected', () => {
  for (const value of ['', '0', '-1', '../1', null]) {
    assert.throws(() => draftKey(value, '500'))
  }
})

test('connection states have user-facing labels', () => {
  assert.equal(connectionLabel('connected'), '접속 중')
  assert.equal(connectionLabel('reconnecting'), '재접속 대기 중')
  assert.equal(connectionLabel('expired'), '연결 유예시간 초과')
  assert.equal(connectionLabel('unknown'), '접속 상태 확인 불가')
})
