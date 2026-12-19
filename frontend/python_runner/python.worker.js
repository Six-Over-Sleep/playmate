import { loadPyodide } from '/pyodide/pyodide.mjs'

const OUTPUT_LIMIT = 32 * 1024
const CODE_LIMIT = 30000
const INPUT_LIMIT = 16000

const send = self.postMessage.bind(self)

// stdout, stderr의 최대 출력 용량 제한
function outputBuffer() {
  const bytes = new Uint8Array(OUTPUT_LIMIT)

  let size = 0
  let truncated = false

  return {
    write(buffer) {
      const count = Math.min(
        buffer.length,
        OUTPUT_LIMIT - size,
      )

      bytes.set(
        buffer.subarray(0, count),
        size,
      )

      size += count

      if (count < buffer.length) {
        truncated = true
      }

      return buffer.length
    },

    text() {
      return new TextDecoder().decode(
        bytes.subarray(0, size),
      )
    },

    truncated() {
      return truncated
    },
  }
}

try {
  // 설치된 로컬 Pyodide 사용
  const pyodide = await loadPyodide({
    indexURL: new URL(
      '/pyodide/',
      self.location.href,
    ).href,
  })

  self.addEventListener(
    'message',
    event => {
      const {
        type,
        code,
        stdin,
      } = event.data ?? {}

      // 실행 요청 검증
      if (
        type !== 'run' ||
        typeof code !== 'string' ||
        typeof stdin !== 'string' ||
        !code.trim() ||
        code.length > CODE_LIMIT ||
        stdin.length > INPUT_LIMIT
      ) {
        send({
          type: 'result',
          status: 'invalid_input',
          stdout: '',
          stderr: '',
          error: 'Invalid input',
        })

        return
      }

      const stdout = outputBuffer()
      const stderr = outputBuffer()

      const input = new TextEncoder().encode(stdin)

      let offset = 0
      let status = 'ok'
      let error = ''

      try {
        // Python input() 처리
        pyodide.setStdin({
          read(buffer) {
            const count = Math.min(
              buffer.length,
              input.length - offset,
            )

            buffer.set(
              input.subarray(
                offset,
                offset + count,
              ),
            )

            offset += count

            return count
          },
        })

        // print() 출력 수집
        pyodide.setStdout({
          write: stdout.write,
        })

        // 오류 출력 수집
        pyodide.setStderr({
          write: stderr.write,
        })

        // Python 코드 실행
        pyodide.globals.set(
          '__playmate_source',
          code,
        )

        // 코드 컴파일 단계에서 문법 오류 분리
        const syntaxError = pyodide.runPython(`
try:
    __playmate_compiled = compile(
        __playmate_source,
        "<submission>",
        "exec"
    )
    __playmate_syntax_error = ""
except SyntaxError as exc:
    __playmate_syntax_error = f"{type(exc).__name__}: {exc}"

__playmate_syntax_error
`)

        if (syntaxError) {
          status = 'syntax_error'
          error = String(syntaxError).slice(0, 8192)
        } else {
          pyodide.runPython(
            'exec(__playmate_compiled, {"__name__": "__main__"})',
          )
        }
      } catch (exception) {
        status = 'runtime_error'

        error = String(
          exception?.message ?? exception,
        ).slice(0, 8192)
      }

      // 과도한 출력 제한
      if (
        stdout.truncated() ||
        stderr.truncated()
      ) {
        status = 'output_limit'
      }

      // 실행 결과 전달
      send({
        type: 'result',
        status,
        stdout: stdout.text(),
        stderr: stderr.text(),
        error,
      })
    },

    // Worker 하나당 한 번만 실행
    { once: true },
  )

  // Python 초기화 완료
  send({
    type: 'ready',
  })
} catch (exception) {
  send({
    type: 'init_error',

    error: String(
      exception?.message ?? exception,
    ).slice(0, 8192),
  })
}