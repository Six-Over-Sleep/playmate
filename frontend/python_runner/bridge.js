const APP_ORIGIN = 'http://localhost:5173'

const CHANNEL = 'playmate-python-v1'

const INIT_TIMEOUT = 60000
const RUN_TIMEOUT = 3000

const CODE_LIMIT = 30000
const INPUT_LIMIT = 16000
const MAX_CASES = 3

const VALID_STATUSES = new Set([
  'ok',
  'runtime_error',
  'invalid_input',
  'output_limit',
])

let activeBatch = null

function send(type, payload = {}) {
  window.parent.postMessage(
    {
      channel: CHANNEL,
      type,
      ...payload,
    },
    APP_ORIGIN,
  )
}

function safeText(value, limit) {
  return typeof value === 'string'
    ? value.slice(0, limit)
    : ''
}

// Worker 실행 결과의 공통 구조
function createResult(status, error = '') {
  return {
    status,
    stdout: '',
    stderr: '',
    error,
  }
}

function executeCase(batch, code, stdin) {
  return new Promise(resolve => {
    let worker = null
    let timer = null
    let settled = false
    let phase = 'init'

    function finish(result) {
      if (settled) return

      settled = true

      window.clearTimeout(timer)

      worker?.terminate()
      worker = null

      batch.cancelCurrent = null

      resolve(result)
    }

    batch.cancelCurrent = () => {
      finish(createResult('cancelled'))
    }

    try {
      worker = new Worker(
        '/python.worker.js',
        { type: 'module' },
      )

      // Python 초기화 제한 시간
      timer = window.setTimeout(() => {
        finish(
          createResult(
            'init_timeout',
            'Python 초기화 시간 초과',
          ),
        )
      }, INIT_TIMEOUT)

      worker.onmessage = ({ data }) => {
        if (
          settled ||
          !data ||
          typeof data !== 'object'
        ) {
          return
        }

        if (
          phase === 'init' &&
          data.type === 'ready'
        ) {
          phase = 'running'

          window.clearTimeout(timer)

          // 실제 Python 실행 시간 제한
          timer = window.setTimeout(() => {
            finish(
              createResult(
                'timeout',
                '실행 제한 시간 3초 초과',
              ),
            )
          }, RUN_TIMEOUT)

          worker.postMessage({
            type: 'run',
            code,
            stdin,
          })

          return
        }

        if (
          phase === 'init' &&
          data.type === 'init_error'
        ) {
          finish(
            createResult(
              'init_error',
              safeText(data.error, 8192),
            ),
          )

          return
        }

        if (
          phase === 'running' &&
          data.type === 'result'
        ) {
          finish({
            status: VALID_STATUSES.has(data.status)
              ? data.status
              : 'worker_error',

            stdout: safeText(data.stdout, 32768),
            stderr: safeText(data.stderr, 32768),
            error: safeText(data.error, 8192),
          })
        }
      }

      worker.onerror = event => {
        finish(
          createResult(
            'worker_error',
            safeText(event.message, 8192),
          ),
        )
      }

      worker.onmessageerror = () => {
        finish(
          createResult(
            'worker_error',
            '잘못된 Worker 응답',
          ),
        )
      }
    } catch (error) {
      finish(
        createResult(
          'worker_error',
          safeText(error?.message, 8192),
        ),
      )
    }
  })
}

function cancelBatch() {
  if (!activeBatch) return

  const batch = activeBatch

  activeBatch = null
  batch.cancelled = true

  batch.cancelCurrent?.()
}

// 공개 테스트 및 사용자 입력 순차 실행
async function runBatch(data) {
  const {
    requestId,
    code,
    inputs,
  } = data

  if (
    typeof requestId !== 'string' ||
    requestId.length > 100
  ) {
    return
  }

  if (
    typeof code !== 'string' ||
    !code.trim() ||
    code.length > CODE_LIMIT ||
    !Array.isArray(inputs) ||
    inputs.length === 0 ||
    inputs.length > MAX_CASES ||
    inputs.some(input =>
      typeof input !== 'string' ||
      input.length > INPUT_LIMIT
    )
  ) {
    send('rejected', {
      requestId,
      error: '잘못된 실행 요청입니다.',
    })

    return
  }

  if (activeBatch) {
    send('rejected', {
      requestId,
      error: '이미 실행 중입니다.',
    })

    return
  }

  const batch = {
    requestId,
    cancelled: false,
    cancelCurrent: null,
  }

  activeBatch = batch

  const results = []

  try {
    for (const stdin of inputs) {
      if (
        batch.cancelled ||
        activeBatch !== batch
      ) {
        return
      }

      const result = await executeCase(
        batch,
        code,
        stdin,
      )

      if (
        batch.cancelled ||
        activeBatch !== batch
      ) {
        return
      }

      results.push(result)
    }

    send('result', {
      requestId,
      results,
    })
  } catch (error) {
    if (activeBatch === batch) {
      send('rejected', {
        requestId,
        error: safeText(error?.message, 8192),
      })
    }
  } finally {
    if (activeBatch === batch) {
      activeBatch = null
    }
  }
}

// 허용된 PLAYMATE 페이지의 요청만 처리
window.addEventListener('message', event => {
  if (
    event.origin !== APP_ORIGIN ||
    event.source !== window.parent
  ) {
    return
  }

  const data = event.data

  if (
    !data ||
    typeof data !== 'object' ||
    data.channel !== CHANNEL
  ) {
    return
  }

  switch (data.type) {
    case 'ping':
      send('ready')
      break

    case 'run':
      void runBatch(data)
      break

    case 'cancel':
      if (
        activeBatch?.requestId === data.requestId
      ) {
        cancelBatch()
      }
      break

    default:
      break
  }
})

window.addEventListener(
  'pagehide',
  cancelBatch,
)