import { useEffect, useRef } from 'react'
import { loader } from '@monaco-editor/react'

import '../runtime/monacoSetup.js'

import { RUNNER_ORIGIN } from '../runtime/runnerOrigin.js'
const CHANNEL = 'playmate-python-v1'

const CONNECTION_TIMEOUT = 10000
const PROBE_TIMEOUT = 65000

export default function RuntimeReadiness({
  onRuntimeChange,
}) {
  const iframeRef = useRef(null)

  useEffect(() => {
    let disposed = false
    let phase = 'connecting'

    let pingTimer = null
    let connectionTimer = null
    let probeTimer = null

    const requestId = crypto.randomUUID()
    const frame = iframeRef.current

    function update(patch) {
      if (disposed) return

      onRuntimeChange(previous => ({
        ...previous,
        ...patch,
      }))
    }

    function post(type, payload = {}) {
      if (!RUNNER_ORIGIN) return
      frame?.contentWindow?.postMessage(
        {
          channel: CHANNEL,
          type,
          ...payload,
        },
        RUNNER_ORIGIN,
      )
    }

    function clearTimers() {
      window.clearInterval(pingTimer)
      window.clearTimeout(connectionTimer)
      window.clearTimeout(probeTimer)
    }

    update({
      editor: 'loading',
      python: 'loading',
      runner: 'loading',
    })

    // 1. Monaco Editor 초기화 확인
    loader.init()
      .then(monaco => {
        if (disposed) return

        const pythonAvailable =
          monaco.languages.getLanguages().some(
            language => language.id === 'python',
          )

        update({
          editor: pythonAvailable
            ? 'ready'
            : 'error',
        })
      })
      .catch(() => {
        update({ editor: 'error' })
      })

    // 2. Python Runner 응답 처리
    function handleMessage(event) {
      if (
        disposed ||
        event.origin !== RUNNER_ORIGIN ||
        event.source !== frame?.contentWindow
      ) {
        return
      }

      const data = event.data

      if (
        !data ||
        data.channel !== CHANNEL
      ) {
        return
      }

      // 실행 서버 연결 성공
      if (
        data.type === 'ready' &&
        phase === 'connecting'
      ) {
        phase = 'probing'

        window.clearInterval(pingTimer)
        window.clearTimeout(connectionTimer)

        // 실제 Python 실행 검증
        probeTimer = window.setTimeout(() => {
          if (phase !== 'probing') return

          post('cancel', { requestId })

          phase = 'failed'

          update({
            python: 'error',
            runner: 'error',
          })
        }, PROBE_TIMEOUT)

        post('run', {
          requestId,
          code: 'print(int(input()) + 1)',
          inputs: ['41'],
        })

        return
      }

      if (
        phase !== 'probing' ||
        data.requestId !== requestId
      ) {
        return
      }

      // 실행 요청 실패
      if (data.type === 'rejected') {
        clearTimers()

        phase = 'failed'

        update({
          python: 'error',
          runner: 'error',
        })

        return
      }

      // Python 테스트 결과 확인
      if (data.type === 'result') {
        clearTimers()

        const result = data.results?.[0]

        const passed =
          Array.isArray(data.results) &&
          data.results.length === 1 &&
          result?.status === 'ok' &&
          typeof result.stdout === 'string' &&
          result.stdout.trim() === '42'

        phase = passed ? 'ready' : 'failed'

        update({
          python: passed ? 'ready' : 'error',
          runner: passed ? 'ready' : 'error',
        })
      }
    }

    window.addEventListener(
      'message',
      handleMessage,
    )

    // 3. 실행 서버 연결 확인
    post('ping')

    pingTimer = window.setInterval(() => {
      if (phase === 'connecting') {
        post('ping')
      }
    }, 500)

    connectionTimer = window.setTimeout(() => {
      if (phase !== 'connecting') return

      phase = 'failed'

      clearTimers()

      update({
        python: 'error',
        runner: 'error',
      })
    }, CONNECTION_TIMEOUT)

    // 4. 대기실 이탈 시 실행 환경 정리
    return () => {
      disposed = true

      clearTimers()

      if (phase === 'probing') {
        post('cancel', { requestId })
      }

      window.removeEventListener(
        'message',
        handleMessage,
      )
    }
  }, [onRuntimeChange])

  return (
    <iframe
      ref={iframeRef}
      src={RUNNER_ORIGIN
        ? `${RUNNER_ORIGIN}/bridge.html`
        : undefined}
      title="Python 실행 환경 사전 검증"
      sandbox="allow-scripts allow-same-origin"
      referrerPolicy="no-referrer"
      hidden
      tabIndex={-1}
    />
  )
}
