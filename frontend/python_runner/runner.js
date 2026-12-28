const code = document.querySelector('#code')
const stdin = document.querySelector('#stdin')
const output = document.querySelector('#output')
const state = document.querySelector('#state')
const run = document.querySelector('#run')
const stop = document.querySelector('#stop')

const INIT_TIMEOUT = 60000
const RUN_TIMEOUT = 3000

const CODE_LIMIT = 30000
const INPUT_LIMIT = 16000

let worker = null
let timer = null

// 실행 종료 및 리소스 정리
function finish(status, text = '') {
  window.clearTimeout(timer)

  timer = null

  worker?.terminate()
  worker = null

  state.textContent = status
  output.textContent = text

  run.disabled = false
  stop.disabled = true
}

// Worker에서 전달받은 문자열 검증
function safeText(value, limit) {
  return typeof value === 'string'
    ? value.slice(0, limit)
    : ''
}

// Python 실행
run.addEventListener('click', () => {
  // 중복 실행 방지
  if (worker) return

  const source = code.value
  const input = stdin.value

  if (
    !source.trim() ||
    source.length > CODE_LIMIT ||
    input.length > INPUT_LIMIT
  ) {
    finish(
      'invalid_input',
      '코드 및 입력 길이를 확인하세요.',
    )

    return
  }

  run.disabled = true
  stop.disabled = false

  state.textContent = 'Python 로딩 중'
  output.textContent = ''

  try {
    // 이전 실행 상태가 남지 않도록 신규 Worker 생성
    const current = new Worker(
      '/python.worker.js',
      { type: 'module' },
    )

    worker = current

    let phase = 'init'

    // Python 초기 로딩 시간 제한
    timer = window.setTimeout(() => {
      if (worker !== current) return

      finish(
        'init_timeout',
        'Python 초기화 시간 초과',
      )
    }, INIT_TIMEOUT)

    current.onmessage = ({ data }) => {
      // 이전 Worker의 응답 무시
      if (
        worker !== current ||
        !data ||
        typeof data !== 'object'
      ) {
        return
      }

      // Python 로딩 완료
      if (
        data.type === 'ready' &&
        phase === 'init'
      ) {
        phase = 'running'

        window.clearTimeout(timer)

        state.textContent = '실행 중'

        // 실제 코드 실행 시간 제한
        timer = window.setTimeout(() => {
          if (worker !== current) return

          finish(
            'timeout',
            '실행 제한 시간 3초 초과',
          )
        }, RUN_TIMEOUT)

        current.postMessage({
          type: 'run',
          code: source,
          stdin: input,
        })

        return
      }

      // Python 초기화 오류
      if (
        data.type === 'init_error' &&
        phase === 'init'
      ) {
        finish(
          'init_error',
          safeText(data.error, 8192),
        )

        return
      }

      // Python 실행 완료
      if (
        data.type === 'result' &&
        phase === 'running'
      ) {
        const statuses = [
          'ok',
          'runtime_error',
          'invalid_input',
          'output_limit',
        ]

        const status = statuses.includes(
          data.status,
        )
          ? data.status
          : 'worker_error'

        finish(
          status,
          [
            'stdout:',
            safeText(data.stdout, 32768),
            '',
            'stderr:',
            safeText(data.stderr, 32768),
            '',
            safeText(data.error, 8192),
          ].join('\n'),
        )
      }
    }

    // Worker 자체 오류
    current.onerror = event => {
      if (worker !== current) return

      finish(
        'worker_error',
        event.message || 'Worker error',
      )
    }

    current.onmessageerror = () => {
      if (worker !== current) return

      finish(
        'worker_error',
        'Invalid worker message',
      )
    }
  } catch (error) {
    finish(
      'worker_error',
      String(error.message ?? error),
    )
  }
})

// 실행 강제 중지
stop.addEventListener('click', () => {
  if (!worker) return

  finish(
    'cancelled',
    '사용자가 실행을 중지했습니다.',
  )
})

// 페이지 이탈 시 Worker 정리
window.addEventListener('pagehide', () => {
  finish('cancelled')
})