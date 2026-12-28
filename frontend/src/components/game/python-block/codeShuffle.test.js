import assert from 'node:assert/strict'
import { test } from 'node:test'

import { getGrowthUrl, getGrowthView } from '../../quiz/growthNavigation.js'
import { dropIndex, indentedCode, isOrderOf, moveBlock } from './blockOrder.js'
import { formatClock, localDeadline, remainingAt, remainingOf, timeGauge } from './countdown.js'
import { describeError, reasonMessage } from './errors.js'
import { formatDuration, formatLimit, formatScore, runDuration, xpMessage } from './labels.js'
import { tokenizePython } from './pythonTokens.js'
import { createStarter, startMessage, startRun } from './startFlow.js'
import { GAME_PATH, parseView, viewUrl } from './views.js'

const httpError = (status, code) => Object.assign(new Error('psycopg2.errors: SELECT secret'), {
  status, data: { detail: 'psycopg2.errors: SELECT secret', ...(code ? { code } : {}) },
})

test('화면 주소는 기존 게임 경로를 쓰고 새로고침해도 같은 화면으로 해석된다', () => {
  assert.equal(getGrowthUrl('game', 'python-block'), GAME_PATH)
  assert.equal(getGrowthView(GAME_PATH, '?view=play').gameId, 'python-block')

  const search = (url) => new URL(url, 'https://example.test').search
  assert.deepEqual(parseView(search(viewUrl('play', { runId: 12 }))), { view: 'play', runId: 12 })
  assert.deepEqual(parseView(search(viewUrl('play'))), { view: 'play', runId: null }, 'run이 없는 기존 주소도 열린다')
  assert.deepEqual(parseView('?view=play&run=abc'), { view: 'play', runId: null })
  assert.deepEqual(parseView(search(viewUrl('result', { runId: 12 }))), { view: 'result', runId: 12 })
  const records = { difficulty: 'HARD', mode: 'PRACTICE', page: 3 }
  assert.deepEqual(parseView(search(viewUrl('records', records))), { view: 'records', ...records })
  assert.deepEqual(parseView(search(viewUrl('rankings', { difficulty: 'EASY' }))), { view: 'rankings', difficulty: 'EASY' })
  for (const bad of ['', '?view=unknown', '?view=result', '?view=result&run=1%20OR%201', '?view=result&run=-1']) {
    assert.deepEqual(parseView(bad), { view: 'start' })
  }
  assert.deepEqual(parseView('?view=records&difficulty=X&mode=Y&page=0'), { view: 'records', difficulty: 'ALL', mode: 'ALL', page: 1 })
})

test('블록 이동은 ID를 중복하거나 빠뜨리지 않는다', () => {
  const order = ['a', 'b', 'c', 'd']
  assert.deepEqual(moveBlock(order, 0, 2), ['b', 'c', 'a', 'd'])
  assert.deepEqual(moveBlock(order, 3, 0), ['d', 'a', 'b', 'c'])
  assert.deepEqual(moveBlock(order, 1, 99), ['a', 'c', 'd', 'b'])
  assert.deepEqual(order, ['a', 'b', 'c', 'd'], '원본 배열은 바뀌지 않는다')
  assert.equal(moveBlock(order, 0, -1), order)
  assert.equal(moveBlock(order, 9, 0), order)
  assert.equal(moveBlock(order, 0, NaN), order)
  for (let from = 0; from < 4; from += 1) {
    for (let to = 0; to < 4; to += 1) assert.deepEqual([...moveBlock(order, from, to)].sort(), order)
  }
})

test('끌어 놓을 위치는 나머지 블록의 중앙값으로 정한다', () => {
  const centers = [50, 150, 250]
  assert.equal(dropIndex(centers, 10), 0)
  assert.equal(dropIndex(centers, 160), 2)
  assert.equal(dropIndex(centers, 999), 3)
})

test('여러 줄 블록의 공백과 줄바꿈을 보존하고 서버 들여쓰기를 모든 줄에 적용한다', () => {
  assert.equal(indentedCode({ indent: 0, code: 'if x:\n    y = "a  b"' }), 'if x:\n    y = "a  b"')
  assert.equal(indentedCode({ indent: 1, code: 'for i in a:\n\n    print(i)' }), '    for i in a:\n\n        print(i)')
})

test('저장된 순서는 서버 블록과 정확히 같은 구성일 때만 인정한다', () => {
  const blocks = [{ id: 'a' }, { id: 'b' }]
  assert.equal(isOrderOf(['b', 'a'], blocks), true)
  for (const bad of [null, {}, 'ab', ['a'], ['a', 'a'], ['a', 'c'], ['a', 'b', 'c'], [1, 2]]) {
    assert.equal(isOrderOf(bad, blocks), false)
  }
})

test('남은 시간은 서버 값으로 계산하고 단조 시계로만 줄어든다', () => {
  const run = { remaining_ms: 42_000, time_limit_ms: 60_000, server_now: '2026-01-01T00:00:18Z', deadline_at: '2026-01-01T00:01:00Z' }
  assert.equal(remainingOf(run), 42_000)
  assert.equal(remainingOf({ ...run, remaining_ms: undefined }), 42_000)
  assert.equal(remainingOf({ ...run, remaining_ms: 999_999 }), 60_000)
  assert.equal(remainingOf({ ...run, remaining_ms: -5 }), 0)
  const deadline = localDeadline(run, 1000)
  assert.equal(remainingAt(deadline, 11_000), 32_000)
  assert.equal(remainingAt(deadline, 999_999), 0)
  assert.equal(formatClock(60_000), '1:00')
  assert.equal(formatClock(1), '0:01')
  assert.equal(formatClock(0), '0:00')
})

test('오류 문구는 서버 원문을 노출하지 않고 처리 여부를 모르는 실패를 구분한다', () => {
  assert.equal(describeError(Object.assign(new Error(), { name: 'AbortError' })), null)
  assert.equal(describeError(httpError(401)).session, true)
  assert.equal(describeError(new Error('fetch failed')).uncertain, true)
  assert.equal(describeError(httpError(503)).uncertain, true)
  const codes = {
    GAME_NOT_PUBLISHED: 403, NO_COHORT: 403, RUN_IN_PROGRESS: 409, RUN_EXPIRED: 409, RUN_FINISHED: 409,
    REQUEST_ID_REUSED: 409, PROBLEM_RETIRED: 409, PROBLEM_DIFFICULTY_CHANGED: 409, RATE_LIMITED: 429,
    RETRY_NOT_FINISHED: 409, DIFFICULTY_MISMATCH: 422, INVALID_FORMAT: 422, SUBMISSION_MISMATCH: 422, RUN_NOT_FOUND: 404,
  }
  const messages = Object.entries(codes).map(([code, status]) => {
    const info = describeError(httpError(status, code))
    assert.equal(info.code, code)
    assert.equal(info.uncertain, false)
    return info.message
  })
  for (const status of [400, 403, 404, 409, 422, 429, 500, 503]) messages.push(describeError(httpError(status)).message)
  messages.push(describeError(httpError(409, 'toString')).message)
  messages.forEach((message) => assert.doesNotMatch(message, /psycopg2|SELECT|undefined|function/))
  assert.match(reasonMessage('GAME_NOT_PUBLISHED'), /공개되지 않은/)
  assert.match(reasonMessage('BANK_INVALID'), /문제를 불러오지 못해/)
})

test('XP 상태별 안내', () => {
  const xp = (xp_status, xp_awarded = 0, is_ranked = true) => xpMessage({ xp_status, xp_awarded, is_ranked })
  assert.match(xp('AWARDED', 10), /10 XP를 받았어요/)
  assert.match(xp('DAILY_LIMIT'), /한도에 도달/)
  assert.match(xp('ALREADY'), /이미 받았어요/)
  assert.match(xp('INELIGIBLE', 0, false), /연습 경기/)
  assert.match(xp('INELIGIBLE', 0, true), /지급 조건/)
  assert.match(xp('UNAVAILABLE'), /지급할 수 없어요/)
  assert.match(xp(null), /확인하지 못했어요/)
})

test('기록이 없는 값은 0으로 표시하지 않는다', () => {
  assert.equal(formatScore(null), '—')
  assert.equal(formatDuration(null), '—')
  assert.equal(formatScore(0), '0점')
  assert.equal(formatDuration(12_340), '12.3초')
  assert.equal(formatDuration(83_000), '1분 23.0초')
  assert.equal(formatLimit(60_000), '1분')
  assert.equal(formatLimit(90_000), '1분 30초')
  assert.equal(runDuration({ started_at: '2026-01-01T00:00:00Z', finished_at: null }), null)
  assert.equal(runDuration({ started_at: '2026-01-01T00:00:00Z', finished_at: '2026-01-01T00:00:05Z' }), 5000)
})

function fakeApi({ start, current }) {
  const calls = []
  return {
    calls,
    start: async (...args) => { calls.push(['start', ...args]); return start() },
    current: async () => { calls.push(['current']); return current() },
  }
}
const fail = (error) => () => { throw error }

test('시작: 재도전은 retry_of를 보내고 이미 진행 중이던 경기는 이어하기로 구분한다', async () => {
  const api = fakeApi({ start: () => ({ created: true, run: { run_id: 1 } }) })
  assert.equal((await startRun(api, { difficulty: 'EASY', retryOf: 9 })).type, 'started')
  assert.deepEqual(api.calls, [['start', 'EASY', 9]])
  const existing = fakeApi({ start: () => ({ created: false, run: { run_id: 1 } }) })
  assert.equal((await startRun(existing, { difficulty: 'EASY' })).resumed, true)
})

test('시작 응답 유실: 다시 시작하지 않고 현재 경기 조회로 확인한다', async () => {
  const created = fakeApi({ start: fail(new Error('lost')), current: () => ({ run: { run_id: 3, difficulty: 'EASY' } }) })
  assert.deepEqual(await startRun(created, { difficulty: 'EASY' }), { type: 'started', run: { run_id: 3, difficulty: 'EASY' }, resumed: false })
  assert.deepEqual(created.calls.map(([name]) => name), ['start', 'current'])

  const absent = fakeApi({ start: fail(httpError(503)), current: () => ({ run: null }) })
  assert.equal((await startRun(absent, { difficulty: 'EASY' })).type, 'not-started')

  const offline = fakeApi({ start: fail(new Error('lost')), current: fail(new Error('lost')) })
  const unknown = await startRun(offline, { difficulty: 'EASY' })
  assert.equal(unknown.type, 'unknown')
  assert.match(startMessage(unknown), /확인하지 못했어요/)
  assert.equal(offline.calls.filter(([name]) => name === 'start').length, 1)
})

test('시작 거절: 진행 중 경기·비공개·문제은행 오류·기수 없음·세션 만료', async () => {
  const running = fakeApi({ start: fail(httpError(409, 'RUN_IN_PROGRESS')), current: () => ({ run: { run_id: 4 } }) })
  assert.equal((await startRun(running, { difficulty: 'HARD' })).type, 'in-progress')

  for (const [status, code] of [[403, 'NO_COHORT'], [403, 'GAME_NOT_PUBLISHED'], [409, 'PROBLEM_RETIRED'], [409, 'PROBLEM_DIFFICULTY_CHANGED'], [429, 'RATE_LIMITED']]) {
    const api = fakeApi({ start: fail(httpError(status, code)) })
    const outcome = await startRun(api, { difficulty: 'EASY' })
    assert.equal(outcome.type, 'error')
    assert.equal(outcome.error.code, code)
    assert.equal(api.calls.length, 1)
  }
  const bank = fakeApi({ start: fail(httpError(503, 'BANK_INVALID')), current: () => ({ run: null }) })
  assert.match(startMessage(await startRun(bank, { difficulty: 'EASY' })), /문제를 불러오지 못해/)

  const session = await startRun(fakeApi({ start: fail(httpError(401)) }), { difficulty: 'EASY' })
  assert.equal(session.error.session, true)
})

test('시작 버튼을 연속으로 눌러도 요청은 한 번만 보낸다', async () => {
  const api = fakeApi({ start: () => ({ created: true, run: { run_id: 1 } }) })
  const start = createStarter(api)
  const first = start({ difficulty: 'EASY' })
  assert.equal(start({ difficulty: 'EASY' }), null)
  await first
  assert.equal(api.calls.length, 1)
  await start({ difficulty: 'EASY' })
  assert.equal(api.calls.length, 2)
})

const typesOf = (code) => tokenizePython(code).filter(({ type }) => type).map(({ type, text }) => [type, text])

test('문법 강조: 어떤 코드든 토큰을 이어 붙이면 원본과 완전히 같다', () => {
  const samples = [
    '', ' ', '\n\n', '    if n > 1:\n\n        print("a  b")\t# 끝  \n',
    'text = """첫 줄\n    둘째 "줄"\n"""\nx = 1', "s = '''닫히지 않음\n  # 문자열 안", 's = "닫히지 않음\nx = 2', "'\\", '"""\\',
    'print("\\"따옴표\\" # 아님", r\'\\d+\', f"{x!r:>10}", b"\\x00")', '<script>alert("x")</script> & &amp;',
    '이름 = "값😀"  # 주석', 'a\r\nb\u00a0c\u2028d', '0x1F 0b10 0o7 1_000.5e-3j .5 1. 1..real', '$ ? ` \\ @x !', '\ud800"',
  ]
  // 규칙 경계를 섞은 입력도 확인한다. 난수 대신 고정된 수열을 써서 항상 같은 결과를 낸다.
  const parts = ['"', "'", '"""', "'''", '\\', '#', '\n', '    ', 'f', 'def', '1.', '(', 'print', '한', '<b>']
  let seed = 7
  for (let count = 0; count < 3000; count += 1) {
    let code = ''
    for (let part = 0; part < 12; part += 1) {
      seed = (seed * 1103515245 + 12345) % 2147483648
      code += parts[Math.floor(seed / 65536) % parts.length]
    }
    samples.push(code)
  }
  for (const code of samples) assert.equal(tokenizePython(code).map(({ text }) => text).join(''), code)
})

test('문법 강조: 키워드·함수·숫자를 구분하고 일반 이름은 기본색으로 둔다', () => {
  assert.deepEqual(typesOf('def total(items):\n    return sum(items) + 1.5'), [
    ['keyword', 'def'], ['function', 'total'], ['keyword', 'return'], ['function', 'sum'], ['number', '1.5'],
  ])
  assert.deepEqual(typesOf('class Box:\n    pass'), [['keyword', 'class'], ['function', 'Box'], ['keyword', 'pass']])
  assert.deepEqual(typesOf('format_value = item1.max'), [], '이름 일부나 속성을 키워드·내장 함수로 보지 않는다')
})

test('문법 강조: 문자열과 주석 안의 키워드·따옴표·#을 따로 칠하지 않는다', () => {
  assert.deepEqual(typesOf('x = "for # in \\" if"  # return "x" 1'), [['string', '"for # in \\" if"'], ['comment', '# return "x" 1']])
  assert.deepEqual(typesOf('"""def\n  # 1\n"""\nif'), [['string', '"""def\n  # 1\n"""'], ['keyword', 'if']])
  assert.deepEqual(typesOf("f'{n}' rb\"x\""), [['string', "f'{n}'"], ['string', 'rb"x"']])
  assert.deepEqual(typesOf('s = "for 1\nif'), [['keyword', 'if']], '닫히지 않은 한 줄 문자열은 그 줄만 일반 텍스트로 둔다')
})

test('진행 바: 0~100%를 벗어나지 않고 30% 이하와 10초 이하에서 단계가 바뀐다', () => {
  assert.deepEqual(timeGauge(90_000, 90_000), { ratio: 1, level: 'normal' })
  assert.deepEqual(timeGauge(99_000, 90_000), { ratio: 1, level: 'normal' })
  assert.equal(timeGauge(27_001, 90_000).level, 'normal')
  assert.deepEqual(timeGauge(27_000, 90_000), { ratio: 0.3, level: 'warning' })
  assert.equal(timeGauge(10_001, 90_000).level, 'warning')
  assert.equal(timeGauge(10_000, 90_000).level, 'danger')
  for (const left of [0, -500]) assert.deepEqual(timeGauge(left, 90_000), { ratio: 0, level: 'danger' })
  for (const limit of [0, undefined, null, NaN]) assert.equal(timeGauge(50_000, limit).ratio, 0)
})

test('높이가 서로 다른 블록에서도 포인터가 지난 중앙값만큼 아래로 간다', () => {
  const heights = [54, 156, 54, 105] // 한 줄·여러 줄 블록이 섞인 목록
  let top = 0
  const centers = heights.map((height) => { const center = top + height / 2; top += height + 8; return center })
  assert.equal(dropIndex(centers, -10), 0)
  centers.forEach((center, index) => {
    assert.equal(dropIndex(centers, center - 1), index)
    assert.equal(dropIndex(centers, center + 1), index + 1)
  })
})
