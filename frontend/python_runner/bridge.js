const APP_ORIGIN = 'http://localhost:5173'

const CHANNEL = 'playmate-python-v1'

const INIT_TIMEOUT = 60000
const RUN_TIMEOUT = 3000

const CODE_LIMIT = 30000
const INPUT_LIMIT = 16000
const MAX_CASES = 3

// 공식 제출: 공개 TC + 비공개 TC
const JUDGE_CASE_COUNTS = new Set([7, 10, 13])

const SYSTEM_FAILURES = new Set([
  'invalid_input',
  'init_timeout',
  'init_error',
  'worker_error',
  'cancelled',
])

const VALID_STATUSES = new Set([
  'ok',
  'syntax_error',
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

// 개별 테스트 케이스 실행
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

// 실행 중인 전체 테스트 취소
function cancelBatch() {
  if (!activeBatch) return

  const batch = activeBatch

  activeBatch = null
  batch.cancelled = true

  batch.cancelCurrent?.()
}

// 일반 실행 및 공식 채점 순차 실행
async function runBatch(data, isJudge = false) {
  const {
    requestId,
    code,
    inputs,
  } = data

  // 요청 ID 검증
  if (
    typeof requestId !== 'string' ||
    !requestId.trim() ||
    requestId.length > 100
  ) {
    return
  }

  // 일반 실행과 공식 채점의 TC 개수 구분
  const validCaseCount =
    Array.isArray(inputs) &&
    (
      isJudge
        ? JUDGE_CASE_COUNTS.has(inputs.length)
        : inputs.length >= 1 &&
          inputs.length <= MAX_CASES
    )

  // 코드 및 입력값 검증
  if (
    typeof code !== 'string' ||
    !code.trim() ||
    code.length > CODE_LIMIT ||
    !validCaseCount ||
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

  // 중복 실행 방지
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
    for (let index = 0; index < inputs.length; index++) {
      // 실행이 취소된 경우 이후 TC 실행 중단
      if (
        batch.cancelled ||
        activeBatch !== batch
      ) {
        return
      }

      const result = await executeCase(
        batch,
        code,
        inputs[index],
      )

      if (
        batch.cancelled ||
        activeBatch !== batch
      ) {
        return
      }

      // 실행 환경 장애 시 나머지 테스트 중단
      if (isJudge && SYSTEM_FAILURES.has(result.status)) {
        send('rejected', {
          requestId,
          error: '채점 환경 오류',
        })

        return
      }

      // 공식 채점은 백엔드 응답 스키마에 맞춰 반환
      results.push(
        isJudge
          ? {
              case_index: index,
              status: result.status,
              stdout: result.stdout,
            }
          : result,
      )

      // 요청한 경우 공식 채점 진행률 반환
      if (isJudge && data.reportProgress === true) {
        send('judge_progress', {
          requestId,
          completed: index + 1,
          total: inputs.length,
        })
      }
    }

    // 일반 실행 결과와 공식 채점 결과 구분
    send(
      isJudge ? 'judge_result' : 'result',
      {
        requestId,
        results,
      },
    )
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
    // Runner 연결 상태 확인
    case 'ping':
      send('ready')
      break

    // 일반 코드 실행
    case 'run':
      void runBatch(data)
      break

    // 공식 정답 제출용 코드 실행
    case 'run_judge':
      void runBatch(data, true)
      break

    // 실행 취소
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

// 페이지 이탈 시 실행 중인 Worker 정리
window.addEventListener(
  'pagehide',
  cancelBatch,
)