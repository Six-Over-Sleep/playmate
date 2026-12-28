import { RUNNER_ORIGIN } from './runnerOrigin.js'
const CHANNEL = 'playmate-python-v1'

const CASE_COUNTS = new Set([7, 10, 13])
const CODE_LIMIT = 30000
const INPUT_LIMIT = 16000
const OUTPUT_LIMIT = 32768

const VALID_STATUSES = new Set([
  'ok',
  'syntax_error',
  'runtime_error',
  'invalid_input',
  'output_limit',
  'timeout',
  'init_timeout',
  'init_error',
  'worker_error',
  'cancelled',
])

// 공식 채점 요청 생성
export function buildJudgeRequest({
  requestId,
  code,
  cases,
}) {
  if (
    typeof requestId !== 'string' ||
    !requestId.trim() ||
    requestId.length > 100
  ) {
    throw new TypeError('Invalid request ID')
  }

  if (
    typeof code !== 'string' ||
    !code.trim() ||
    code.length > CODE_LIMIT
  ) {
    throw new TypeError('Invalid Python code')
  }

  if (
    !Array.isArray(cases) ||
    !CASE_COUNTS.has(cases.length)
  ) {
    throw new TypeError('Invalid test case count')
  }

  const inputs = Array.from(
    cases,
    (item, index) => {
      if (
        item?.case_index !== index ||
        typeof item.input !== 'string' ||
        item.input.length > INPUT_LIMIT
      ) {
        throw new TypeError('Invalid test case')
      }

      return item.input
    },
  )

  return {
    channel: CHANNEL,
    type: 'run_judge',
    requestId,
    code,
    inputs,
  }
}

// FastAPI에 전달할 결과만 추출
export function parseJudgeResults(results, count) {
  if (
    !CASE_COUNTS.has(count) ||
    !Array.isArray(results) ||
    results.length !== count
  ) {
    throw new TypeError('Invalid result count')
  }

  return {
    results: Array.from(
      results,
      (item, index) => {
        if (
          item?.case_index !== index ||
          !VALID_STATUSES.has(item.status) ||
          typeof item.stdout !== 'string' ||
          item.stdout.length > OUTPUT_LIMIT
        ) {
          throw new TypeError('Invalid judge result')
        }

        return {
          case_index: index,
          status: item.status,
          stdout: item.stdout,
        }
      },
    ),
  }
}

// 공식 채점 실행 및 응답 수신
export async function runBrowserJudge({
  runnerWindow,
  requestId,
  code,
  cases,
  signal,
  onProgress,
  eventTarget = window,
  timeoutMs = 180000,
}) {
  if (!RUNNER_ORIGIN) {
    throw new Error('Python Runner is not configured')
  }

  const request = buildJudgeRequest({
    requestId,
    code,
    cases,
  })

  if (
    !runnerWindow ||
    typeof runnerWindow.postMessage !== 'function'
  ) {
    throw new Error('Python Runner is unavailable')
  }

  if (
    !Number.isInteger(timeoutMs) ||
    timeoutMs < 1 ||
    timeoutMs > 180000
  ) {
    throw new TypeError('Invalid timeout')
  }

  if (signal?.aborted) {
    throw new Error('Judge cancelled')
  }

  return new Promise((resolve, reject) => {
    let timer = null
    let settled = false
    let completed = 0

    function cleanup() {
      clearTimeout(timer)

      eventTarget.removeEventListener(
        'message',
        handleMessage,
      )

      signal?.removeEventListener(
        'abort',
        handleAbort,
      )
    }

    function finish(error, result) {
      if (settled) return

      settled = true
      cleanup()

      if (error) {
        reject(error)
      } else {
        resolve(result)
      }
    }

    function cancelRunner() {
      try {
        runnerWindow.postMessage(
          {
            channel: CHANNEL,
            type: 'cancel',
            requestId,
          },
          RUNNER_ORIGIN,
        )
      } catch {
        // 연결 종료 상태에서도 자원 정리
      }
    }

    function handleAbort() {
      cancelRunner()

      finish(new Error('Judge cancelled'))
    }

    function handleMessage(event) {
      // 다른 Origin 및 iframe의 응답 차단
      if (
        event.origin !== RUNNER_ORIGIN ||
        event.source !== runnerWindow
      ) {
        return
      }

      const data = event.data

      if (
        data?.channel !== CHANNEL ||
        data.requestId !== requestId
      ) {
        return
      }

      // 현재 요청의 유효한 진행률만 수신
      if (data.type === 'judge_progress') {
        if (
          Number.isInteger(data.completed) &&
          data.completed > completed &&
          data.total === cases.length &&
          data.completed <= data.total
        ) {
          completed = data.completed

          onProgress?.({
            completed,
            total: data.total,
          })
        }

        return
      }

      if (data.type === 'rejected') {
        finish(new Error('Judge request rejected'))
        return
      }

      if (data.type !== 'judge_result') {
        return
      }

      try {
        const report = parseJudgeResults(
          data.results,
          cases.length,
        )

        finish(null, report)
      } catch (error) {
        finish(error)
      }
    }

    eventTarget.addEventListener(
      'message',
      handleMessage,
    )

    signal?.addEventListener(
      'abort',
      handleAbort,
      { once: true },
    )

    // 전체 공식 채점 시간 제한: 최대 180초
    timer = setTimeout(() => {
      cancelRunner()

      finish(new Error('Judge timeout'))
    }, timeoutMs)

    try {
      runnerWindow.postMessage(
        {
          ...request,
          reportProgress: typeof onProgress === 'function',
        },
        RUNNER_ORIGIN,
      )
    } catch (error) {
      finish(error)
    }
  })
}
