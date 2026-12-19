import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { runInNewContext } from 'node:vm'

const APP_ORIGIN = 'http://localhost:5173'
const CHANNEL = 'playmate-python-v1'

const source = readFileSync(
  new URL('./bridge.js', import.meta.url),
  'utf8',
)

const flush = () =>
  new Promise(resolve => setImmediate(resolve))

// 실제 브라우저 대신 메시지와 Worker를 모의 실행
function setup() {
  const messages = []
  const workers = []
  const listeners = new Map()
  const timers = new Map()

  let timerId = 0

  const parent = {
    postMessage(data, origin) {
      messages.push({ data, origin })
    },
  }

  const window = {
    parent,

    addEventListener(type, handler) {
      listeners.set(type, handler)
    },

    setTimeout(handler, delay) {
      const id = ++timerId

      timers.set(id, {
        handler,
        delay,
      })

      return id
    },

    clearTimeout(id) {
      timers.delete(id)
    },
  }

  class MockWorker {
    constructor(url, options) {
      this.url = url
      this.options = options
      this.requests = []
      this.terminated = false

      workers.push(this)
    }

    postMessage(data) {
      this.requests.push(data)
    }

    terminate() {
      this.terminated = true
    }

    emit(data) {
      this.onmessage?.({ data })
    }
  }

  runInNewContext(source, {
    window,
    Worker: MockWorker,
    console,
  })

  function send(
    data,
    origin = APP_ORIGIN,
    messageSource = parent,
  ) {
    listeners.get('message')?.({
      origin,
      source: messageSource,
      data: {
        channel: CHANNEL,
        ...data,
      },
    })
  }

  function run(overrides = {}) {
    send({
      type: 'run',
      requestId: 'request-1',
      code: 'print(42)',
      inputs: [''],
      ...overrides,
    })
  }

  function fireTimeout(delay) {
    for (const [id, timer] of timers) {
      if (timer.delay === delay) {
        timers.delete(id)
        timer.handler()
      }
    }
  }

  return {
    messages,
    workers,
    listeners,
    timers,
    send,
    run,
    fireTimeout,
  }
}

function completeWorker(worker, stdout = '42\n') {
  worker.emit({ type: 'ready' })

  worker.emit({
    type: 'result',
    status: 'ok',
    stdout,
    stderr: '',
    error: '',
  })
}

test('정상 Origin의 ping 요청에 응답한다', () => {
  const env = setup()

  env.send({ type: 'ping' })

  assert.equal(env.messages.length, 1)
  assert.equal(env.messages[0].data.type, 'ready')
  assert.equal(env.messages[0].origin, APP_ORIGIN)
})

test('다른 Origin의 요청을 무시한다', () => {
  const env = setup()

  env.send(
    { type: 'ping' },
    'https://invalid.example',
  )

  assert.equal(env.messages.length, 0)
})

test('부모 iframe이 아닌 메시지 출처를 차단한다', () => {
  const env = setup()

  env.send(
    { type: 'ping' },
    APP_ORIGIN,
    {},
  )

  assert.equal(env.messages.length, 0)
})

test('잘못된 통신 채널을 무시한다', () => {
  const env = setup()

  env.send({
    type: 'ping',
    channel: 'invalid-channel',
  })

  assert.equal(env.messages.length, 0)
})

test('빈 Python 코드는 실행하지 않는다', () => {
  const env = setup()

  env.run({ code: '   ' })

  assert.equal(env.workers.length, 0)
  assert.equal(
    env.messages[0].data.type,
    'rejected',
  )
})

test('코드 길이 제한을 초과하면 거절한다', () => {
  const env = setup()

  env.run({
    code: 'a'.repeat(30001),
  })

  assert.equal(env.workers.length, 0)
  assert.equal(
    env.messages[0].data.type,
    'rejected',
  )
})

test('테스트 케이스 3개 초과 요청을 거절한다', () => {
  const env = setup()

  env.run({
    inputs: ['1', '2', '3', '4'],
  })

  assert.equal(env.workers.length, 0)
  assert.equal(
    env.messages[0].data.type,
    'rejected',
  )
})

test('입력값 길이 제한을 검증한다', () => {
  const env = setup()

  env.run({
    inputs: ['a'.repeat(16001)],
  })

  assert.equal(env.workers.length, 0)
  assert.equal(
    env.messages[0].data.type,
    'rejected',
  )
})

test('Python 실행 결과와 요청 ID를 반환한다', async () => {
  const env = setup()

  env.run()

  completeWorker(env.workers[0])

  await flush()

  const result = env.messages[0].data

  assert.equal(result.type, 'result')
  assert.equal(result.requestId, 'request-1')
  assert.equal(result.results[0].status, 'ok')
  assert.equal(result.results[0].stdout, '42\n')

  assert.equal(
    env.workers[0].terminated,
    true,
  )
})

test('각 테스트 케이스는 별도 Worker에서 순차 실행한다', async () => {
  const env = setup()

  env.run({
    inputs: ['1', '2'],
  })

  assert.equal(env.workers.length, 1)

  completeWorker(env.workers[0], '1\n')

  await flush()

  assert.equal(env.workers.length, 2)
  assert.equal(env.workers[0].terminated, true)

  completeWorker(env.workers[1], '2\n')

  await flush()

  const results = env.messages[0].data.results

  assert.equal(results.length, 2)
  assert.equal(results[0].stdout, '1\n')
  assert.equal(results[1].stdout, '2\n')
  assert.equal(env.workers[1].terminated, true)
})

test('실행 중 중복 요청을 차단한다', () => {
  const env = setup()

  env.run()

  env.run({
    requestId: 'request-2',
  })

  assert.equal(env.workers.length, 1)
  assert.equal(
    env.messages[0].data.type,
    'rejected',
  )
})

test('Worker 초기화 시간 초과를 처리한다', async () => {
  const env = setup()

  env.run()

  env.fireTimeout(60000)

  await flush()

  assert.equal(
    env.messages[0].data.results[0].status,
    'init_timeout',
  )

  assert.equal(env.workers[0].terminated, true)
})

test('Python 실행 시간 3초 초과를 처리한다', async () => {
  const env = setup()

  env.run()

  env.workers[0].emit({
    type: 'ready',
  })

  env.fireTimeout(3000)

  await flush()

  assert.equal(
    env.messages[0].data.results[0].status,
    'timeout',
  )

  assert.equal(env.workers[0].terminated, true)
})

test('실행 취소 시 Worker 종료 및 이전 결과 무시', async () => {
  const env = setup()

  env.run()

  const worker = env.workers[0]

  worker.emit({
    type: 'ready',
  })

  env.send({
    type: 'cancel',
    requestId: 'request-1',
  })

  assert.equal(worker.terminated, true)

  completeWorker(worker)

  await flush()

  assert.equal(env.messages.length, 0)
  assert.equal(env.timers.size, 0)
})

test('실행 취소 후 새로운 요청을 실행할 수 있다', async () => {
  const env = setup()

  env.run()

  env.send({
    type: 'cancel',
    requestId: 'request-1',
  })

  await flush()

  env.run({
    requestId: 'request-2',
  })

  completeWorker(env.workers[1])

  await flush()

  assert.equal(
    env.messages[0].data.requestId,
    'request-2',
  )
})

test('과도한 Worker 출력은 길이를 제한한다', async () => {
  const env = setup()

  env.run()

  completeWorker(
    env.workers[0],
    'A'.repeat(50000),
  )

  await flush()

  assert.equal(
    env.messages[0].data.results[0].stdout.length,
    32768,
  )
})

test('페이지 이탈 시 실행 중인 Worker를 정리한다', async () => {
  const env = setup()

  env.run()

  env.listeners.get('pagehide')?.()

  await flush()

  assert.equal(env.workers[0].terminated, true)
  assert.equal(env.timers.size, 0)
  assert.equal(env.messages.length, 0)
})

// 공식 채점 실행 검증
for (const count of [7, 10, 13]) {
  test(`공식 채점 ${count}개 TC를 순차 실행한다`, async () => {
    const env = setup()

    env.run({
      type: 'run_judge',
      inputs: Array.from(
        { length: count },
        (_, index) => String(index),
      ),
    })

    for (let index = 0; index < count; index++) {
      assert.equal(
        env.workers.length,
        index + 1,
      )

      completeWorker(
        env.workers[index],
        `${index}\n`,
      )

      await flush()

      assert.equal(
        env.workers[index].terminated,
        true,
      )
    }

    const result = env.messages[0].data

    assert.equal(result.type, 'judge_result')
    assert.equal(result.requestId, 'request-1')
    assert.equal(result.results.length, count)

    result.results.forEach((item, index) => {
      assert.equal(item.case_index, index)
      assert.equal(item.status, 'ok')
      assert.equal(item.stdout, `${index}\n`)

      assert.deepEqual(
        Object.keys(item).sort(),
        ['case_index', 'status', 'stdout'],
      )
    })
  })
}


for (const count of [0, 6, 8, 14]) {
  test(`잘못된 공식 채점 TC 개수 ${count}개를 차단한다`, () => {
    const env = setup()

    env.run({
      type: 'run_judge',
      inputs: Array(count).fill('1'),
    })

    assert.equal(env.workers.length, 0)

    assert.equal(
      env.messages[0].data.type,
      'rejected',
    )
  })
}


test('일반 실행 중 공식 채점 요청을 차단한다', () => {
  const env = setup()

  env.run()

  env.run({
    type: 'run_judge',
    requestId: 'judge-2',
    inputs: Array(7).fill('1'),
  })

  assert.equal(env.workers.length, 1)

  assert.equal(
    env.messages[0].data.type,
    'rejected',
  )
})


test('공식 채점 중 일반 실행 요청을 차단한다', () => {
  const env = setup()

  env.run({
    type: 'run_judge',
    inputs: Array(7).fill('1'),
  })

  env.run({
    requestId: 'run-2',
  })

  assert.equal(env.workers.length, 1)

  assert.equal(
    env.messages[0].data.type,
    'rejected',
  )
})


test('공식 채점 취소 시 나머지 TC를 실행하지 않는다', async () => {
  const env = setup()

  env.run({
    type: 'run_judge',
    inputs: Array(13).fill('1'),
  })

  const worker = env.workers[0]

  env.send({
    type: 'cancel',
    requestId: 'request-1',
  })

  completeWorker(worker)

  await flush()

  assert.equal(worker.terminated, true)
  assert.equal(env.workers.length, 1)
  assert.equal(env.messages.length, 0)
  assert.equal(env.timers.size, 0)
})


test('공식 채점에서 시간 초과 결과를 반환한다', async () => {
  const env = setup()

  env.run({
    type: 'run_judge',
    inputs: Array(7).fill('1'),
  })

  env.workers[0].emit({
    type: 'ready',
  })

  env.fireTimeout(3000)

  await flush()

  for (let index = 1; index < 7; index++) {
    completeWorker(env.workers[index])

    await flush()
  }

  const result = env.messages[0].data

  assert.equal(result.type, 'judge_result')
  assert.equal(result.results.length, 7)
  assert.equal(result.results[0].status, 'timeout')
})

test('공식 채점 진행률을 순차적으로 전달한다', async () => {
  const env = setup()

  env.run({
    type: 'run_judge',
    reportProgress: true,
    inputs: Array(7).fill('1'),
  })

  for (let index = 0; index < 7; index++) {
    completeWorker(env.workers[index])

    await flush()
  }

  const progress = env.messages
    .map(message => message.data)
    .filter(data => data.type === 'judge_progress')

  assert.equal(progress.length, 7)

  progress.forEach((item, index) => {
    assert.equal(item.completed, index + 1)
    assert.equal(item.total, 7)
  })

  assert.equal(
    env.messages.at(-1).data.type,
    'judge_result',
  )
})


test('시스템 오류 시 나머지 공식 테스트를 중단한다', async () => {
  const env = setup()

  env.run({
    type: 'run_judge',
    inputs: Array(13).fill('1'),
  })

  env.workers[0].emit({
    type: 'init_error',
    error: 'Initialization failed',
  })

  await flush()

  assert.equal(env.workers.length, 1)
  assert.equal(env.workers[0].terminated, true)
  assert.equal(env.timers.size, 0)

  assert.equal(
    env.messages.at(-1).data.type,
    'rejected',
  )
})