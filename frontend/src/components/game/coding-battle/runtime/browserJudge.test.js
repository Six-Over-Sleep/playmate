import test from 'node:test'
import assert from 'node:assert/strict'

import {
  buildJudgeRequest,
  parseJudgeResults,
  runBrowserJudge,
} from './browserJudge.js'

const CHANNEL = 'playmate-python-v1'
const ORIGIN = 'http://127.0.0.1:4174'

function makeCases(count = 7) {
  return Array.from(
    { length: count },
    (_, index) => ({
      case_index: index,
      input: String(index),
    }),
  )
}

function makeResults(count = 7) {
  return Array.from(
    { length: count },
    (_, index) => ({
      case_index: index,
      status: 'ok',
      stdout: `${index}\n`,
    }),
  )
}

function setup() {
  const messages = []
  const listeners = new Set()

  const runnerWindow = {
    postMessage(data, origin) {
      messages.push({ data, origin })
    },
  }

  const eventTarget = {
    addEventListener(type, callback) {
      listeners.add(callback)
    },

    removeEventListener(type, callback) {
      listeners.delete(callback)
    },
  }

  function emit(
    data,
    origin = ORIGIN,
    source = runnerWindow,
  ) {
    for (const callback of [...listeners]) {
      callback({
        origin,
        source,
        data: {
          channel: CHANNEL,
          requestId: 'judge-1',
          ...data,
        },
      })
    }
  }

  function run(overrides = {}) {
    return runBrowserJudge({
      runnerWindow,
      eventTarget,
      requestId: 'judge-1',
      code: 'print(input())',
      cases: makeCases(),
      ...overrides,
    })
  }

  return {
    runnerWindow,
    messages,
    listeners,
    emit,
    run,
  }
}


for (const count of [7, 10, 13]) {
  test(`${count}개 공식 채점 요청 생성`, () => {
    const request = buildJudgeRequest({
      requestId: 'judge-1',
      code: 'print(input())',
      cases: makeCases(count),
    })

    assert.equal(request.type, 'run_judge')
    assert.equal(request.inputs.length, count)
    assert.equal(request.inputs[0], '0')
  })
}


test('잘못된 TC 개수 차단', () => {
  assert.throws(() => {
    buildJudgeRequest({
      requestId: 'judge-1',
      code: 'print(1)',
      cases: makeCases(14),
    })
  }, TypeError)
})


test('잘못된 TC 순서 차단', () => {
  const cases = makeCases()

  cases[1].case_index = 0

  assert.throws(() => {
    buildJudgeRequest({
      requestId: 'judge-1',
      code: 'print(1)',
      cases,
    })
  }, TypeError)
})


test('빈 Python 코드 차단', () => {
  assert.throws(() => {
    buildJudgeRequest({
      requestId: 'judge-1',
      code: '   ',
      cases: makeCases(),
    })
  }, TypeError)
})


test('백엔드 전달용 채점 결과 생성', () => {
  const results = makeResults()

  results[0].passed = true
  results[0].expected = 'SECRET'

  const report = parseJudgeResults(results, 7)

  assert.equal(report.results.length, 7)

  assert.deepEqual(
    Object.keys(report.results[0]).sort(),
    ['case_index', 'status', 'stdout'],
  )
})


test('누락된 채점 결과 차단', () => {
  assert.throws(() => {
    parseJudgeResults(makeResults(6), 7)
  }, TypeError)
})


test('중복된 결과 인덱스 차단', () => {
  const results = makeResults()

  results[1].case_index = 0

  assert.throws(() => {
    parseJudgeResults(results, 7)
  }, TypeError)
})


test('허용되지 않은 결과 상태 차단', () => {
  const results = makeResults()

  results[0].status = 'ACCEPTED'

  assert.throws(() => {
    parseJudgeResults(results, 7)
  }, TypeError)
})


test('출력 길이 제한 검증', () => {
  const results = makeResults()

  results[0].stdout = 'a'.repeat(32769)

  assert.throws(() => {
    parseJudgeResults(results, 7)
  }, TypeError)
})


test('공식 채점 실행 및 정상 응답 처리', async () => {
  const env = setup()
  const pending = env.run()

  assert.equal(
    env.messages[0].data.type,
    'run_judge',
  )

  env.emit({
    type: 'judge_result',
    results: makeResults(),
  })

  const report = await pending

  assert.equal(report.results.length, 7)
  assert.equal(env.listeners.size, 0)
})


test('잘못된 Origin과 출처의 응답 무시', async () => {
  const env = setup()
  const pending = env.run()

  const result = {
    type: 'judge_result',
    results: makeResults(),
  }

  env.emit(result, 'https://invalid.example')
  env.emit(result, ORIGIN, {})

  assert.equal(env.listeners.size, 1)

  env.emit(result)

  await pending

  assert.equal(env.listeners.size, 0)
})


test('다른 요청 ID의 응답 무시', async () => {
  const env = setup()
  const pending = env.run()

  env.emit({
    type: 'judge_result',
    requestId: 'other-request',
    results: makeResults(),
  })

  assert.equal(env.listeners.size, 1)

  env.emit({
    type: 'judge_result',
    results: makeResults(),
  })

  await pending

  assert.equal(env.listeners.size, 0)
})


test('채점 요청 거절 처리', async () => {
  const env = setup()
  const pending = env.run()

  const rejected = assert.rejects(
    pending,
    /Judge request rejected/,
  )

  env.emit({ type: 'rejected' })

  await rejected

  assert.equal(env.listeners.size, 0)
})


test('채점 중 취소 및 리스너 정리', async () => {
  const env = setup()
  const controller = new AbortController()

  const pending = env.run({
    signal: controller.signal,
  })

  const rejected = assert.rejects(
    pending,
    /Judge cancelled/,
  )

  controller.abort()

  await rejected

  assert.equal(
    env.messages.at(-1).data.type,
    'cancel',
  )

  assert.equal(env.listeners.size, 0)
})


test('전체 채점 시간 초과 처리', async () => {
  const env = setup()

  await assert.rejects(
    env.run({ timeoutMs: 10 }),
    /Judge timeout/,
  )

  assert.equal(
    env.messages.at(-1).data.type,
    'cancel',
  )

  assert.equal(env.listeners.size, 0)
})

test('유효한 채점 진행률만 전달한다', async () => {
  const env = setup()
  const progress = []

  const pending = env.run({
    onProgress: item => progress.push(item),
  })

  env.emit({
    type: 'judge_progress',
    completed: 1,
    total: 7,
  })

  // 중복 진행률 무시
  env.emit({
    type: 'judge_progress',
    completed: 1,
    total: 7,
  })

  // 잘못된 진행률 무시
  env.emit({
    type: 'judge_progress',
    completed: 8,
    total: 7,
  })

  env.emit({
    type: 'judge_progress',
    completed: 2,
    total: 7,
  })

  env.emit({
    type: 'judge_result',
    results: makeResults(),
  })

  await pending

  assert.deepEqual(progress, [
    { completed: 1, total: 7 },
    { completed: 2, total: 7 },
  ])
})