import assert from 'node:assert/strict'
import test from 'node:test'
import { createHints, hintMode } from './hints.js'

function fixture() {
  const run = { run_id: 9, run_status: 'RUNNING', is_ranked: false }
  const state = { run, editable: true, left: 1000, calls: [], events: [] }
  const controller = {
    getState: () => state,
    canEdit: () => state.editable,
    remaining: () => state.left,
    check: () => state.events.push('check'),
  }
  state.hints = createHints({
    runId: 9, controller, onSession: () => state.events.push('session'),
    update: value => { state.panel = value },
    load: (id, level, signal) => new Promise((resolve, reject) => {
      state.calls.push({ id, level, signal, resolve, reject })
    }),
  })
  return state
}
const first = { run_id: 9, level: 1, text: '<b>text</b>' }

test('탭 이탈 초기화 후 이전 단계 캐시와 늦은 응답을 모두 폐기한다', async () => {
  const s = fixture()
  const firstRequest = s.hints.show(1)
  s.calls[0].resolve(first)
  await firstRequest
  const secondRequest = s.hints.show(2)
  s.hints.close(true)
  assert.equal(s.calls[1].signal.aborted, true)
  s.calls[1].resolve({ ...first, level: 2 })
  await secondRequest
  assert.equal(s.panel, null)
  const retry = s.hints.show(1)
  assert.equal(s.calls.length, 3)
  s.calls[2].resolve(first)
  await retry
  assert.deepEqual(s.panel.texts, [first.text])
})

test('공식·모드 불명·종료 경기에는 힌트를 요청하지 않는다', async () => {
  const s = fixture()
  for (const value of [true, undefined, null, 0]) {
    s.run.is_ranked = value
    assert.equal(hintMode(s.run), value === true ? 'guide' : null)
    await s.hints.show(1)
  }
  s.run.is_ranked = false
  s.run.run_status = 'CLEARED'
  await s.hints.show(1)
  assert.equal(s.calls.length, 0)
})

test('단계별 직접 요청과 연속 클릭 차단 및 접기 후 캐시', async () => {
  const s = fixture()
  await s.hints.show(2)
  const one = s.hints.show(1)
  await s.hints.show(1)
  assert.equal(s.panel.loading, 1)
  s.calls[0].resolve(first)
  await one
  assert.deepEqual(s.panel.texts, [first.text])
  const two = s.hints.show(2)
  s.calls[1].resolve({ ...first, level: 2, text: 'two' })
  await two
  s.hints.close()
  await s.hints.show(1)
  assert.deepEqual(s.panel.texts, [first.text, 'two'])
  assert.deepEqual(s.calls.map(c => [c.id, c.level]), [[9, 1], [9, 2]])
})

test('경기 변경·제출 잠금·복구·마감·종료·로그아웃 후 늦은 응답 무시', async () => {
  for (const change of [
    s => { s.run.run_id++ }, s => { s.editable = false }, s => { s.needsCheck = true },
    s => { s.left = 0 }, s => { s.run.run_status = 'FAILED' }, s => s.hints.cancel(),
  ]) {
    const s = fixture()
    const task = s.hints.show(1)
    change(s)
    s.calls[0].resolve(first)
    await task
    assert.deepEqual(s.panel.texts, [])
  }
})

test('닫고 다시 열 때 취소를 무시한 이전 요청이 새 응답을 덮지 않는다', async () => {
  const s = fixture()
  const old = s.hints.show(1)
  s.hints.close()
  assert.ok(s.calls[0].signal.aborted)
  const next = s.hints.show(1)
  s.calls[1].resolve(first)
  await next
  s.calls[0].reject({ status: 401 })
  await old
  assert.deepEqual(s.panel.texts, [first.text])
  assert.deepEqual(s.events, [])
})

test('잘못된 응답을 저장하지 않고 수동 재요청', async () => {
  for (const patch of [{ run_id: 10 }, { level: 2 }, { text: ' ' }]) {
    const s = fixture()
    const task = s.hints.show(1)
    s.calls[0].resolve({ ...first, ...patch })
    await task
    assert.ok(s.panel.retry)
    const retry = s.hints.show(1)
    s.calls[1].resolve(first)
    await retry
    assert.deepEqual(s.panel.texts, [first.text])
  }
})

test('인증 만료와 경기 재확인은 패널을 닫고 기존 처리로 넘긴다', async () => {
  for (const status of [401, 403, 404, 409]) {
    const s = fixture()
    const task = s.hints.show(1)
    s.calls[0].reject({ status })
    await task
    assert.equal(s.panel, null)
    assert.deepEqual(s.events, [status === 401 ? 'session' : 'check'])
  }
})

test('미제작·파라미터 오류와 일시적 조회 실패를 구별하고 1단계를 유지한다', async () => {
  for (const status of [422, 429, 500, 503, undefined, 'missing']) {
    const s = fixture()
    const task = s.hints.show(1)
    s.calls[0].resolve(first)
    await task
    const two = s.hints.show(2)
    s.calls[1].reject(status === 'missing' ? { status: 503, data: { code: 'HINT_UNAVAILABLE' } } : { status })
    await two
    assert.equal(Boolean(s.panel.retry), ![422, 'missing'].includes(status))
    assert.equal(s.panel.message.includes('준비'), status === 'missing')
    assert.deepEqual(s.panel.texts, [first.text])
    assert.equal(s.calls.length, 2)
  }
})
