import assert from 'node:assert/strict'
import { test } from 'node:test'

import { createDraftStorage, DRAFT_PREFIX, PENDING_PREFIX } from './draftStorage.js'
import {
  createRunController, EXPIRY_CHECK_DELAYS_MS, RESEND_DELAYS_MS, RESYNC_INTERVAL_MS,
} from './runController.js'

const BLOCKS = [
  { id: 'aaaaaaaaaaaa', indent: 0, code: 'total = 0' },
  { id: 'bbbbbbbbbbbb', indent: 0, code: 'for n in [1, 2]:\n    total += n' },
  { id: 'cccccccccccc', indent: 0, code: 'print(total)' },
]
const IDS = BLOCKS.map((block) => block.id)
const T0 = Date.parse('2026-12-21T00:00:00Z')

const httpError = (status, code) => Object.assign(new Error('raw server text'), { status, data: { detail: 'raw', code } })
const networkError = () => new Error('네트워크 실패')

/** 시간·타이머·서버를 모두 가짜로 바꾼 실행 환경. */
function setup({ member = 7, storage = memoryStorage(), session = memoryStorage(), limit = 60_000, ids = [], api: overrides = {} } = {}) {
  let clock = 0
  let nextTimer = 1
  let uuid = 0
  const timers = new Map()
  const calls = []
  const server = { startedAt: 0, used: 0, status: 'RUNNING' }

  const runNow = (patch = {}) => {
    const remaining = Math.max(0, server.startedAt + limit - clock)
    return {
      run_id: 11, difficulty: 'EASY', is_ranked: true, run_status: server.status,
      attempts_used: server.used, max_attempts: 3, remaining_attempts: 3 - server.used,
      time_limit_ms: limit, remaining_ms: remaining,
      started_at: new Date(T0).toISOString(),
      deadline_at: new Date(T0 + limit).toISOString(),
      server_now: new Date(T0 + clock).toISOString(),
      finished_at: null, score: null, xp_status: null, xp_awarded: 0,
      problem: { problem_id: 'p', difficulty: 'EASY', topic: 't', title: '합계', description: '설명', blocks: BLOCKS },
      ...patch,
    }
  }
  const wrong = (patch = {}) => {
    server.used += 1
    if (server.used === 3) server.status = 'FAILED'
    return { attempt_no: server.used, correct: false, replayed: false, run: runNow(), ...patch }
  }
  const handlers = {
    current: async () => ({ run: runNow(), expired_run_id: null }),
    run: async () => runNow(),
    submit: async () => wrong(),
    abandon: async () => { server.status = 'ABANDONED'; return runNow() },
    ...overrides,
  }
  const api = Object.fromEntries(['current', 'run', 'submit', 'abandon', 'result', 'start'].map((name) => [
    name,
    (...args) => {
      calls.push([name, ...args])
      return handlers[name](...args)
    },
  ]))
  const controller = createRunController({
    api,
    createDrafts: async () => createDraftStorage(member, storage, session),
    requestId: () => ids[uuid++] ?? `uuid-${uuid}`,
    now: () => clock,
    schedule: (fn, ms) => { timers.set(nextTimer, { at: clock + ms, fn }); return nextTimer++ },
    cancel: (id) => timers.delete(id),
  })
  const flush = async () => { for (let i = 0; i < 20; i += 1) await Promise.resolve() }
  const advance = async (ms) => {
    const end = clock + ms
    for (;;) {
      const due = [...timers].filter(([, timer]) => timer.at <= end).sort((a, b) => a[1].at - b[1].at)[0]
      if (!due) break
      timers.delete(due[0])
      clock = Math.max(clock, due[1].at)
      due[1].fn()
      await flush()
    }
    clock = end
    await flush()
  }
  const count = (name) => calls.filter(([called]) => called === name).length
  return { controller, handlers, server, calls, count, runNow, wrong, flush, advance, storage, timers, state: () => controller.getState() }
}

function memoryStorage(initial = {}) {
  const map = new Map(Object.entries(initial))
  return {
    get length() { return map.size },
    key: (index) => [...map.keys()][index] ?? null,
    getItem: (key) => map.get(key) ?? null,
    setItem: (key, value) => map.set(key, String(value)),
    removeItem: (key) => map.delete(key),
    dump: () => Object.fromEntries(map),
  }
}

function deferred() {
  let resolve
  let reject
  const promise = new Promise((ok, no) => { resolve = ok; reject = no })
  return { promise, resolve, reject }
}

test('화면에 들어오면 현재 경기만 조회해 복원하고 새 경기나 결과를 요청하지 않는다', async () => {
  const t = setup()
  await t.controller.connect()
  assert.equal(t.state().phase, 'playing')
  assert.deepEqual(t.state().order, IDS)
  assert.deepEqual(t.calls.map(([name]) => name), ['current'])
})

test('진행 중인 경기가 없으면 none, 방금 만료됐으면 해당 경기의 결과로 보낸다', async () => {
  const none = setup({ api: { current: async () => ({ run: null, expired_run_id: null }) } })
  await none.controller.connect()
  assert.equal(none.state().phase, 'none')

  const expired = setup({ api: { current: async () => ({ run: null, expired_run_id: 9 }) } })
  await expired.controller.connect()
  assert.equal(expired.state().phase, 'finished')
  assert.equal(expired.state().finishedRunId, 9)
})

test('제출은 request_id와 화면에 보이는 순서만 보내고, 오답이면 서버 값으로 기회가 줄어든다', async () => {
  const t = setup()
  await t.controller.connect()
  t.controller.move(0, 2)
  await t.controller.submit()
  const [, runId, payload] = t.calls.find(([name]) => name === 'submit')
  assert.equal(runId, 11)
  assert.deepEqual(Object.keys(payload).sort(), ['order', 'requestId'])
  assert.deepEqual([...payload.order], [IDS[1], IDS[2], IDS[0]])
  assert.equal(t.state().phase, 'playing')
  assert.equal(t.state().run.remaining_attempts, 2)
  assert.equal(t.state().feedback.tone, 'wrong')
  assert.equal(t.count('result'), 0)
})

test('제출 응답을 기다리는 동안 연속 클릭과 블록 이동을 막는다', async () => {
  const wait = deferred()
  const t = setup({ api: { submit: () => wait.promise } })
  await t.controller.connect()
  void t.controller.submit()
  void t.controller.submit()
  void t.controller.resend()
  assert.equal(t.controller.move(0, 1), false)
  assert.equal(t.count('submit'), 1)
  assert.equal(t.controller.canSubmit(), false)
  wait.resolve(t.wrong())
  await t.flush()
  assert.equal(t.state().busy, null)
})

test('방금 오답이었던 순서는 그대로 다시 제출할 수 없고, 바꾸면 새 request_id로 제출한다', async () => {
  const t = setup()
  await t.controller.connect()
  await t.controller.submit()
  await t.controller.submit()
  assert.equal(t.count('submit'), 1)
  t.controller.move(0, 1)
  await t.controller.submit()
  const ids = t.calls.filter(([name]) => name === 'submit').map(([, , payload]) => payload.requestId)
  assert.deepEqual(ids, ['uuid-1', 'uuid-2'])
})

test('정답과 세 번째 오답은 서버의 run_status에 따라 결과로 이동한다', async () => {
  const cleared = setup()
  cleared.handlers.submit = async () => ({
    attempt_no: 1, correct: true, replayed: false, run: cleared.runNow({ run_status: 'CLEARED', attempts_used: 1 }),
  })
  await cleared.controller.connect()
  await cleared.controller.submit()
  assert.equal(cleared.state().phase, 'finished')
  assert.equal(cleared.state().finishedRunId, 11)

  const failed = setup()
  await failed.controller.connect()
  for (let i = 0; i < 3; i += 1) {
    failed.controller.move(0, 2)
    await failed.controller.submit()
  }
  assert.equal(failed.state().run.run_status, 'FAILED')
  assert.equal(failed.state().phase, 'finished')
})

test('응답 유실: 같은 request_id와 배열로만 재전송하고 자동 재전송은 횟수를 제한한다', async () => {
  const t = setup({ api: { submit: async () => { throw networkError() } } })
  await t.controller.connect()
  await t.controller.submit()
  assert.equal(t.controller.move(0, 1), false, '재전송 중에는 순서를 바꿀 수 없다')
  await t.advance(20_000)
  assert.equal(t.count('submit'), 1 + RESEND_DELAYS_MS.length)

  t.handlers.submit = async () => t.wrong({ replayed: true })
  await t.controller.resend()
  const payloads = t.calls.filter(([name]) => name === 'submit').map(([, , payload]) => payload)
  assert.equal(new Set(payloads.map((payload) => payload.requestId)).size, 1)
  payloads.forEach((payload) => assert.deepEqual([...payload.order], IDS))
  assert.equal(t.state().pending, null)
  assert.match(t.state().feedback.text, /앞서 보낸 1번째 제출은 오답/)
  assert.equal(t.count('start'), 0)
})

test('503과 시간 초과도 실패로 단정하지 않고, 요청 제한(429)에도 같은 제출을 유지한다', async () => {
  const t = setup({ api: { submit: async () => { throw httpError(503) } } })
  await t.controller.connect()
  await t.controller.submit()
  assert.equal(t.state().pending.requestId, 'uuid-1')
  t.handlers.submit = async () => { throw httpError(429, 'RATE_LIMITED') }
  await t.advance(RESEND_DELAYS_MS[0])
  assert.equal(t.state().pending.requestId, 'uuid-1')
  const before = t.count('submit')
  await t.advance(10_000)
  assert.equal(t.count('submit'), before, '429 뒤에는 자동으로 다시 보내지 않는다')
})

test('replayed 응답이어도 화면 전환은 현재 run_status만 따른다', async () => {
  const t = setup()
  t.handlers.submit = async () => ({ attempt_no: 1, correct: false, replayed: true, run: t.runNow({ run_status: 'EXPIRED' }) })
  await t.controller.connect()
  await t.controller.submit()
  assert.equal(t.state().phase, 'finished')
  assert.equal(t.state().run.run_status, 'EXPIRED')
})

test('잘못된 형식(422)은 기회를 줄이지 않고 서버 상태를 다시 읽은 뒤 새 제출을 허용한다', async () => {
  const t = setup({ api: { submit: async () => { throw httpError(422, 'SUBMISSION_MISMATCH') } } })
  await t.controller.connect()
  await t.controller.submit()
  assert.equal(t.state().run.remaining_attempts, 3)
  assert.equal(t.state().pending, null)
  assert.equal(t.count('run'), 1)
  assert.doesNotMatch(t.state().feedback.text, /raw/)
  assert.equal(t.controller.canSubmit(), true)
})

test('RUN_FINISHED·RUN_EXPIRED·REQUEST_ID_REUSED는 경기 조회로 실제 상태를 확인한다', async () => {
  for (const code of ['RUN_FINISHED', 'RUN_EXPIRED']) {
    const t = setup({ api: { submit: async () => { throw httpError(409, code) } } })
    t.handlers.run = async () => t.runNow({ run_status: 'EXPIRED' })
    await t.controller.connect()
    await t.controller.submit()
    assert.equal(t.state().phase, 'finished')
  }
  const reused = setup({ api: { submit: async () => { throw httpError(409, 'REQUEST_ID_REUSED') } } })
  await reused.controller.connect()
  await reused.controller.submit()
  assert.equal(reused.state().phase, 'playing')
  assert.equal(reused.state().pending, null)
  assert.equal(reused.controller.canSubmit(), true)
})

test('거절 뒤 상태 조회까지 실패하면 확인하기 전까지 제출을 잠근다', async () => {
  const t = setup({ api: { submit: async () => { throw httpError(409, 'RUN_FINISHED') }, run: async () => { throw networkError() } } })
  await t.controller.connect()
  await t.controller.submit()
  assert.equal(t.state().needsCheck, true)
  assert.equal(t.controller.canSubmit(), false)
  t.handlers.run = async () => t.runNow()
  await t.controller.check()
  assert.equal(t.state().needsCheck, false)
  assert.equal(t.controller.canSubmit(), true)
})

test('타이머: 진행 중에는 서버를 부르지 않고 0이 되면 제출을 잠그고 서버 상태를 확인한다', async () => {
  const t = setup()
  await t.controller.connect()
  await t.advance(59_000)
  assert.equal(t.calls.length, 1)
  assert.equal(t.controller.remaining(), 1000)
  t.handlers.run = async () => t.runNow({ run_status: 'EXPIRED' })
  await t.advance(1000)
  assert.equal(t.state().expired, true)
  assert.equal(t.controller.canSubmit(), false)
  assert.equal(t.controller.move(0, 1), false)
  await t.advance(EXPIRY_CHECK_DELAYS_MS[0])
  assert.equal(t.state().phase, 'finished')
  assert.equal(t.count('run'), 1)
  assert.equal(t.count('abandon'), 0)
})

test('마감 직후 서버가 계속 RUNNING이면 제한된 횟수만 확인하고 버튼으로 넘긴다', async () => {
  const t = setup({ api: { run: null } })
  t.handlers.run = async () => t.runNow()
  await t.controller.connect()
  await t.advance(300_000)
  assert.equal(t.count('run'), EXPIRY_CHECK_DELAYS_MS.length)
  assert.equal(t.state().needsCheck, true)
  t.server.status = 'EXPIRED'
  await t.controller.check()
  assert.equal(t.state().phase, 'finished')
})

test('마감 확인 중 네트워크가 끊겨도 제한된 횟수만 시도한다', async () => {
  const t = setup({ api: { run: async () => { throw networkError() } } })
  await t.controller.connect()
  await t.advance(300_000)
  assert.equal(t.count('run'), EXPIRY_CHECK_DELAYS_MS.length)
  assert.equal(t.state().phase, 'playing')
  assert.equal(t.state().needsCheck, true)
})

test('화면 타이머가 서버보다 빨랐으면 서버가 준 남은 시간으로 보정하고 다시 제출할 수 있다', async () => {
  const t = setup()
  await t.controller.connect()
  t.server.startedAt = 5000 // 서버 기준 마감이 5초 뒤라고 가정
  await t.advance(60_300)
  assert.equal(t.state().expired, false)
  assert.ok(t.controller.remaining() > 4000)
  assert.equal(t.controller.canSubmit(), true)
})

test('탭 복귀와 재방문에도 제한 시간이 초기화되지 않는다', async () => {
  const t = setup()
  await t.controller.connect()
  await t.advance(20_000)
  t.controller.resync()
  await t.flush()
  assert.equal(t.count('run'), 1)
  assert.equal(t.controller.remaining(), 40_000)
  t.controller.resync()
  await t.flush()
  assert.equal(t.count('run'), 1, `${RESYNC_INTERVAL_MS}ms 안에는 다시 부르지 않는다`)

  t.controller.disconnect()
  await t.advance(10_000)
  await t.controller.connect()
  assert.equal(t.controller.remaining(), 30_000)
  assert.equal(t.count('abandon'), 0, '화면 이탈은 포기가 아니다')
})

test('새로고침하면 배열하던 순서를 복원하고, 저장소에는 공개 블록 ID만 남는다', async () => {
  const storage = memoryStorage()
  const first = setup({ storage })
  await first.controller.connect()
  first.controller.move(0, 2)
  assert.deepEqual(storage.dump(), { [`${DRAFT_PREFIX}7:11`]: JSON.stringify([IDS[1], IDS[2], IDS[0]]) })
  first.controller.disconnect()

  const second = setup({ storage })
  await second.controller.connect()
  assert.deepEqual(second.state().order, [IDS[1], IDS[2], IDS[0]])

  const other = setup({ storage, member: 8 })
  await other.controller.connect()
  assert.deepEqual(other.state().order, IDS, '다른 회원의 저장값은 쓰지 않는다')
})

test('손상되거나 블록이 다른 저장값은 버리고 서버 순서로 복구하며, 종료하면 저장값을 지운다', async () => {
  for (const value of ['{broken', '"text"', JSON.stringify([IDS[0], IDS[0], IDS[1]]), JSON.stringify([...IDS, 'dddddddddddd'])]) {
    const storage = memoryStorage({ [`${DRAFT_PREFIX}7:11`]: value })
    const t = setup({ storage })
    await t.controller.connect()
    assert.deepEqual(t.state().order, IDS)
    assert.deepEqual(storage.dump(), {})
  }
  const storage = memoryStorage({ [`${DRAFT_PREFIX}7:5`]: '[]', [`${DRAFT_PREFIX}8:5`]: '[]', other: 'keep' })
  const t = setup({ storage })
  await t.controller.connect()
  t.controller.move(0, 1)
  assert.deepEqual(Object.keys(storage.dump()).sort(), ['other', `${DRAFT_PREFIX}7:11`, `${DRAFT_PREFIX}8:5`])
  await t.controller.abandon()
  assert.deepEqual(Object.keys(storage.dump()).sort(), ['other', `${DRAFT_PREFIX}8:5`])
})

test('저장소를 쓸 수 없어도 게임은 진행된다', async () => {
  const blocked = { get length() { throw new Error('blocked') }, getItem() { throw new Error('blocked') }, setItem() { throw new Error('quota') }, removeItem() { throw new Error('blocked') } }
  const t = setup({ storage: blocked })
  await t.controller.connect()
  assert.equal(t.controller.move(0, 1), true)
  assert.equal(t.state().phase, 'playing')
})

test('포기: 마감 후라면 서버가 준 EXPIRED를 그대로 쓰고, 유실되면 상태를 확인한다', async () => {
  const late = setup()
  late.handlers.abandon = async () => late.runNow({ run_status: 'EXPIRED' })
  await late.controller.connect()
  await late.controller.abandon()
  assert.equal(late.state().run.run_status, 'EXPIRED')
  assert.equal(late.state().phase, 'finished')

  const lost = setup({ api: { abandon: async () => { throw networkError() } } })
  await lost.controller.connect()
  await lost.controller.abandon()
  assert.equal(lost.state().phase, 'playing')
  assert.equal(lost.state().busy, null)
  assert.equal(lost.count('abandon'), 1)
  lost.handlers.run = async () => lost.runNow({ run_status: 'ABANDONED' })
  await lost.controller.abandon()
  assert.equal(lost.state().phase, 'finished')
})

test('늦게 도착한 이전 응답은 최신 상태를 덮어쓰지 않는다', async () => {
  const slow = deferred()
  const t = setup()
  await t.controller.connect()
  const stale = t.runNow()
  await t.advance(6000)
  t.handlers.run = () => slow.promise
  t.controller.resync()
  await t.controller.submit()
  assert.equal(t.state().run.remaining_attempts, 2)
  slow.resolve(stale)
  await t.flush()
  assert.equal(t.state().run.remaining_attempts, 2)

  // 화면을 떠난 뒤의 응답도 무시한다
  const leave = deferred()
  t.controller.move(0, 1)
  t.handlers.submit = () => leave.promise
  void t.controller.submit()
  t.controller.disconnect()
  const before = t.state()
  leave.resolve(t.wrong())
  await t.flush()
  assert.equal(t.state(), before)
})

test('세션이 만료되면 모든 자동 동작을 멈춘다', async () => {
  const t = setup({ api: { submit: async () => { throw httpError(401) } } })
  await t.controller.connect()
  await t.controller.submit()
  assert.equal(t.state().phase, 'session')
  const calls = t.calls.length
  await t.advance(300_000)
  assert.equal(t.calls.length, calls)

  const first = setup({ api: { current: async () => { throw httpError(401) } } })
  await first.controller.connect()
  assert.equal(first.state().phase, 'session')
})

test('경기 조회가 실패하면 오류 화면을 보이고 다시 시도하면 복원된다', async () => {
  const t = setup({ api: { current: async () => { throw httpError(503) } } })
  await t.controller.connect()
  assert.equal(t.state().phase, 'error')
  assert.doesNotMatch(t.state().error.message, /raw/)
  t.handlers.current = async () => ({ run: t.runNow(), expired_run_id: null })
  await t.controller.connect()
  assert.equal(t.state().phase, 'playing')
})

// ------------------------------------------------------------ 새로고침 복구
const UUID_A = '3f0c1f0e-6f0b-4d6a-9a51-0d6d3c1b2a01'
const UUID_B = '3f0c1f0e-6f0b-4d6a-9a51-0d6d3c1b2a02'
const PENDING_KEY = `${PENDING_PREFIX}7:11`
const pendingValue = (patch = {}) => JSON.stringify({ requestId: UUID_A, order: IDS, ...patch })
/** 같은 저장소와 같은 서버 상태로 새 화면을 연다(새로고침). */
function reopen(previous, options = {}) {
  previous.controller.disconnect()
  const next = setup({ storage: previous.storage, session: previous.session, ids: [UUID_B], ...options })
  Object.assign(next.server, previous.server)
  return next
}
const submitted = (t) => t.calls.filter(([name]) => name === 'submit').map(([, , payload]) => payload)

test('미확정 제출은 요청을 보내기 전에 저장하고 결과를 받으면 지운다', async () => {
  const session = memoryStorage()
  let atRequest = null
  const t = setup({ session, ids: [UUID_A] })
  t.handlers.submit = async () => { atRequest = session.dump(); return t.wrong() }
  await t.controller.connect(11)
  await t.controller.submit()
  assert.deepEqual(atRequest, { [PENDING_KEY]: pendingValue() }, '회원·경기 구분, request_id, 공개 블록 ID만 저장한다')
  assert.deepEqual(session.dump(), {})
})

test('응답 유실 후 새로고침: 같은 request_id와 배열로 확인하고 그동안 새 제출을 막는다', async () => {
  const session = memoryStorage()
  const first = setup({ session, ids: [UUID_A], api: { submit: async () => { throw networkError() } } })
  await first.controller.connect(11)
  first.controller.move(0, 2)
  const order = [...first.state().order]
  await first.controller.submit()

  const reply = deferred()
  const second = reopen({ ...first, session })
  second.handlers.submit = () => reply.promise
  await second.controller.connect(11)
  assert.deepEqual(second.state().order, order)
  assert.equal(second.controller.canSubmit(), false)
  assert.equal(second.controller.move(0, 1), false)
  reply.resolve({ ...second.wrong(), replayed: true })
  await second.flush()
  assert.deepEqual(submitted(second).map((payload) => [payload.requestId, [...payload.order]]), [[UUID_A, order]])
  assert.equal(second.state().run.remaining_attempts, 2)
  assert.match(second.state().feedback.text, /앞서 보낸 1번째/)
  assert.deepEqual(session.dump(), {})
  assert.equal(second.controller.canSubmit(), false, '방금 오답인 배열 그대로는 다시 제출할 수 없다')
  second.controller.move(0, 1)
  second.handlers.submit = async () => second.wrong()
  await second.controller.submit()
  assert.equal(submitted(second).at(-1).requestId, UUID_B)
})

test('새로고침 뒤에도 자동 재전송은 제한된 횟수만 하고 확정될 때까지 저장값을 유지한다', async () => {
  const session = memoryStorage({ [PENDING_KEY]: pendingValue() })
  const t = setup({ session, api: { submit: async () => { throw httpError(503) } } })
  await t.controller.connect(11)
  await t.advance(30_000)
  assert.equal(t.count('submit'), 1 + RESEND_DELAYS_MS.length)
  assert.equal(new Set(submitted(t).map((payload) => payload.requestId)).size, 1)
  for (const [status, code] of [[429, 'RATE_LIMITED'], [404, 'RUN_NOT_FOUND'], [403]]) {
    t.handlers.submit = async () => { throw httpError(status, code) }
    await t.controller.resend()
    assert.equal(t.state().pending.requestId, UUID_A)
    assert.deepEqual(session.dump(), { [PENDING_KEY]: pendingValue() })
  }
  t.handlers.submit = async () => { throw httpError(422, 'SUBMISSION_MISMATCH') }
  await t.controller.resend()
  assert.equal(t.state().pending, null)
  assert.deepEqual(session.dump(), {})
})

test('세션이 만료돼도 미확정 제출은 남아 다시 로그인하면 이어서 확인한다', async () => {
  const session = memoryStorage()
  const first = setup({ session, ids: [UUID_A], api: { submit: async () => { throw httpError(401) } } })
  await first.controller.connect(11)
  await first.controller.submit()
  assert.equal(first.state().phase, 'session')
  const second = reopen({ ...first, session })
  await second.controller.connect(11)
  await second.flush()
  assert.deepEqual(submitted(second).map((payload) => payload.requestId), [UUID_A])
})

test('종료된 경기를 새로고침하면 상태별 결과로 이동하고 임시 저장을 모두 지운다', async () => {
  for (const status of ['CLEARED', 'FAILED', 'EXPIRED', 'ABANDONED']) {
    const session = memoryStorage({ [PENDING_KEY]: pendingValue() })
    const storage = memoryStorage({ [`${DRAFT_PREFIX}7:11`]: JSON.stringify(IDS) })
    const t = setup({ session, storage })
    t.server.status = status
    await t.controller.connect(11)
    assert.deepEqual([t.state().phase, t.state().finishedRunId, t.state().run.run_status], ['finished', 11, status])
    assert.deepEqual(t.calls.map(([name]) => name), ['run'], '재전송·시작·결과 요청 없이 경기 조회만 한다')
    assert.deepEqual([session.dump(), storage.dump()], [{}, {}])
  }
})

test('run 번호가 있으면 그 경기만 조회하고, 없거나 남의 경기면 404 오류로 처리한다', async () => {
  const t = setup()
  await t.controller.connect(11)
  assert.deepEqual(t.calls.map(([name, id]) => [name, id]), [['run', 11]])
  assert.equal(t.state().phase, 'playing')

  const session = memoryStorage({ [PENDING_KEY]: pendingValue() })
  const other = setup({ member: 8, session, api: { run: async () => { throw httpError(404, 'RUN_NOT_FOUND') } } })
  await other.controller.connect(11)
  assert.deepEqual([other.state().phase, other.state().error.code, other.state().pending], ['error', 'RUN_NOT_FOUND', null])
  assert.equal(other.count('submit'), 0)
  assert.deepEqual(session.dump(), { [PENDING_KEY]: pendingValue() }, '원래 회원의 값은 건드리지 않는다')
})

test('다른 회원·다른 경기의 미확정 제출은 복원하지 않는다', async () => {
  const session = memoryStorage({ [`${PENDING_PREFIX}8:11`]: pendingValue(), [`${PENDING_PREFIX}7:5`]: pendingValue() })
  const t = setup({ session })
  await t.controller.connect(11)
  await t.flush()
  assert.equal(t.state().pending, null)
  assert.equal(t.count('submit'), 0)
  assert.deepEqual(Object.keys(session.dump()), [`${PENDING_PREFIX}8:11`])
})

test('회원을 확인하지 못했는데 미확정 제출이 있으면 새 제출을 만들지 않고 다시 시도하게 한다', async () => {
  const session = memoryStorage({ [PENDING_KEY]: pendingValue() })
  const unknown = setup({ member: null, session })
  await unknown.controller.connect(11)
  assert.equal(unknown.state().phase, 'error')
  assert.equal(unknown.count('submit'), 0)
  const clean = setup({ member: null })
  await clean.controller.connect(11)
  assert.equal(clean.state().phase, 'playing')
})

test('형식이 잘못된 UUID나 블록 배열의 저장값은 버리고 정상 진행한다', async () => {
  const bad = [
    '{broken', 'null', '[]', '"text"', pendingValue({ requestId: 'not-a-uuid' }), pendingValue({ requestId: `${UUID_A}0` }),
    pendingValue({ requestId: 1 }), pendingValue({ order: [IDS[0], IDS[0], IDS[1]] }), pendingValue({ order: IDS.slice(1) }),
    pendingValue({ order: [...IDS, 'dddddddddddd'] }), pendingValue({ order: 'abc' }),
  ]
  for (const value of bad) {
    const session = memoryStorage({ [PENDING_KEY]: value })
    const t = setup({ session })
    await t.controller.connect(11)
    await t.flush()
    assert.equal(t.count('submit'), 0, value)
    assert.deepEqual([t.state().pending, t.state().order, t.controller.canSubmit()], [null, IDS, true], value)
    assert.deepEqual(session.dump(), {}, value)
  }
})

test('sessionStorage를 쓸 수 없어도 제출과 재전송은 그대로 동작한다', async () => {
  const broken = () => { throw new Error('blocked') }
  const blocked = { get length() { return broken() }, key: broken, getItem: broken, setItem: broken, removeItem: broken }
  for (const session of [blocked, null]) {
    const t = setup({ session, storage: session, ids: [UUID_A], api: { submit: async () => { throw networkError() } } })
    await t.controller.connect(11)
    await t.controller.submit()
    t.handlers.submit = async () => t.wrong()
    await t.advance(RESEND_DELAYS_MS[0])
    assert.deepEqual(submitted(t).map((payload) => payload.requestId), [UUID_A, UUID_A])
    assert.equal(t.state().run.remaining_attempts, 2)
  }
})
