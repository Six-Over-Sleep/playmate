import {
  useCallback,
  useEffect,
  useRef,
  useState,
} from 'react'

import styles from '../battleArena.module.css'

import { runBrowserJudge } from '../runtime/browserJudge'

import { battleApi } from '../runtime/liveBattleApi'

import {
  loadSavedSubmission,
  saveSubmissionJob,
  removeSavedSubmission,
  restoreSubmissionJob,
} from '../runtime/liveSubmissionRecovery'

import {
  createSubmissionJob,
  advanceLiveSubmission,
} from '../runtime/liveSubmission'

import {
  canSubmitLive,
  getLiveSubmitLabel,
  isDefiniteRejection,
  getSubmissionError,
} from '../runtime/liveSubmissionUi'

import { RUNNER_ORIGIN } from '../runtime/runnerOrigin.js'
import { BATTLE_MODE } from '../runtime/battleConfig.js'
const CHANNEL = 'playmate-python-v1'

const STATUS_LABELS = {
  syntax_error: '문법 오류',
  ok: '실행 성공',
  runtime_error: '실행 오류',
  invalid_input: '입력 오류',
  output_limit: '출력 제한 초과',
  timeout: '시간 초과',
  init_timeout: '초기화 시간 초과',
  init_error: 'Python 초기화 실패',
  worker_error: '실행 환경 오류',
  cancelled: '실행 중지',
}

// 줄바꿈 형식 및 마지막 공백 정규화
const JUDGE_LABELS = {
  SYNTAX_ERROR: '문법 오류',
  ACCEPTED: '정답입니다!',
  WRONG_ANSWER: '오답입니다.',
  RUNTIME_ERROR: '실행 오류',
  TIME_LIMIT: '시간 초과',
  OUTPUT_LIMIT: '출력 제한 초과',
  SYSTEM_ERROR: '채점 환경 오류',
}

function normalizeOutput(value) {
  return String(value ?? '')
    .replace(/\r\n?/g, '\n')
    .trimEnd()
}

function safeText(value, limit) {
  return typeof value === 'string'
    ? value.slice(0, limit)
    : ''
}

function sanitizeResult(value) {
  return {
    status:
      typeof value?.status === 'string' &&
      Object.hasOwn(STATUS_LABELS, value.status)
        ? value.status
        : 'worker_error',

    stdout: safeText(value?.stdout, 32768),
    stderr: safeText(value?.stderr, 32768),
    error: safeText(value?.error, 8192),
  }
}

export default function PythonRunConsole({
  code,
  examples,
  difficulty,
  expired,
  endsAt,
  attempts,
  onAttemptUsed,
  onAccepted,
  allowDemoSubmit = true,
  liveMatchId = null,
  liveMemberId = null,
  playerProgress = null,
  onSubmissionState,
}) {
  const iframeRef = useRef(null)
  const pendingRef = useRef(null)
  const timerRef = useRef(null)
  const judgeAbortRef = useRef(null)
  const [initialJob] = useState(() =>
    liveMatchId && liveMemberId
      ? loadSavedSubmission(liveMemberId, liveMatchId)
      : null,
  )

  const liveJobRef = useRef(initialJob)

  const [retryLive, setRetryLive] = useState(
    Boolean(initialJob),
  )

  const pendingSubmissionId =
    playerProgress?.pending_submission_id || null

  const recovering = retryLive ||
    Boolean(pendingSubmissionId)
  const [liveAccepted, setLiveAccepted] = useState(false)

  const live = liveMatchId !== null

  const runtimeEnabled = Boolean(RUNNER_ORIGIN) && (
    live
      ? BATTLE_MODE === 'live'
      : import.meta.env.DEV
  )

  const [judging, setJudging] = useState(false)
  const [demoPassed, setDemoPassed] = useState(false)

  const [ready, setReady] = useState(false)
  const [busy, setBusy] = useState(false)

  const [mode, setMode] = useState('public')
  const [stdin, setStdin] = useState('')

  const [results, setResults] = useState([])
  const [customResult, setCustomResult] = useState(null)
  const [message, setMessage] = useState(
    'Python 실행 서버 연결 중...',
  )

  const post = useCallback((type, payload = {}) => {
    const target = iframeRef.current?.contentWindow

    if (!target || !RUNNER_ORIGIN) return false

    target.postMessage(
      {
        channel: CHANNEL,
        type,
        ...payload,
      },
      RUNNER_ORIGIN,
    )

    return true
  }, [])

  // 실행 종료 및 타이머 정리
  const clearPending = useCallback(() => {
    window.clearTimeout(timerRef.current)

    timerRef.current = null
    pendingRef.current = null
  }, [])

  const stopExecution = useCallback((
    reason = '실행을 중지했습니다.',
  ) => {
    const pending = pendingRef.current

    if (!pending) return

    post('cancel', {
      requestId: pending.id,
    })

    clearPending()

    setBusy(false)
    setMessage(reason)
  }, [post, clearPending])

  // Python Runner 연결 및 메시지 수신
  useEffect(() => {
    function handleMessage(event) {
      if (
        event.origin !== RUNNER_ORIGIN ||
        event.source !== iframeRef.current?.contentWindow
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

      if (data.type === 'ready') {
        setReady(true)

        setMessage(previous =>
          previous === 'Python 실행 서버 연결 중...' ||
          previous === 'Python 실행 서버에 연결하지 못했습니다.'
            ? '코드를 실행해 주세요.'
            : previous,
        )

        return
      }

      const pending = pendingRef.current

      if (
        !pending ||
        data.requestId !== pending.id
      ) {
        return
      }

      if (
        data.type !== 'result' &&
        data.type !== 'rejected'
      ) {
        return
      }

      clearPending()
      setBusy(false)

      if (data.type === 'rejected') {
        setMessage(
          safeText(data.error, 8192) ||
          '실행 요청이 실패했습니다.',
        )

        return
      }

      if (
        !Array.isArray(data.results) ||
        data.results.length !== pending.count
      ) {
        setMessage('잘못된 실행 결과입니다.')
        return
      }

      const received = data.results.map(
        sanitizeResult,
      )

      if (pending.mode === 'public') {
        const checked = received.map(
          (result, index) => ({
            ...result,

            expected: pending.expected[index],

            passed:
              result.status === 'ok' &&
              normalizeOutput(result.stdout) ===
              normalizeOutput(
                pending.expected[index],
              ),
          }),
        )

        setResults(checked)

        const passed = checked.filter(
          result => result.passed,
        ).length

        setMessage(
          `${passed}/${checked.length}개 테스트 통과`,
        )
      } else {
        setCustomResult(received[0])

        setMessage(
          STATUS_LABELS[received[0].status],
        )
      }
    }

    window.addEventListener(
      'message',
      handleMessage,
    )

    // iframe 로딩 시점에 따른 메시지 유실 방지
    post('ping')

    const pingTimer = window.setInterval(() => {
      post('ping')
    }, 500)

    const connectTimer = window.setTimeout(() => {
      window.clearInterval(pingTimer)

      setMessage(previous =>
        previous === 'Python 실행 서버 연결 중...'
          ? 'Python 실행 서버에 연결하지 못했습니다.'
          : previous,
      )
    }, 10000)

    return () => {
      window.removeEventListener(
        'message',
        handleMessage,
      )

      window.clearInterval(pingTimer)
      window.clearTimeout(connectTimer)

      if (pendingRef.current) {
        post('cancel', {
          requestId: pendingRef.current.id,
        })
      }

      clearPending()
    }
  }, [post, clearPending])

  // 대결 제한 시간 종료 시 Python 실행 중단
  useEffect(() => {
    if (expired) {
      stopExecution(
        '대결 제한 시간이 종료되었습니다.',
      )
    }
  }, [expired, stopExecution])

  // 컴포넌트 종료 시 공식 채점 정리
  useEffect(() => {
    return () => {
      const controller = judgeAbortRef.current

      judgeAbortRef.current = null
      controller?.abort()
    }
  }, [])

  // 개발용 데모만 경기 마감 시 즉시 중단한다.
  useEffect(() => {
    if (expired && !live) {
      judgeAbortRef.current?.abort()
    }
  }, [expired, live])

  // 개발용 공식 정답 제출
  async function handleLiveSubmit() {
    if (
      !runtimeEnabled ||
      judgeAbortRef.current ||
      pendingRef.current
    ) {
      return
    }

    const existing = liveJobRef.current

    if (!ready) {
      setMessage('Python 실행 환경을 준비하는 중입니다.')
      return
    }

    if (!canSubmitLive({
      player: playerProgress,
      ready,
      busy,
      expired: expired || Date.now() >= endsAt,
      retry: Boolean(existing || pendingSubmissionId),
      accepted: liveAccepted,
    })) {
      return
    }

    let job = existing

    const controller = new AbortController()

    judgeAbortRef.current = controller

    setBusy(true)
    setJudging(true)
    setRetryLive(false)

    setMessage(
      existing || pendingSubmissionId
        ? '기존 제출 상태를 확인하는 중...'
        : '서버에 정답 제출 중...',
    )

    const active = () =>
      !controller.signal.aborted &&
      judgeAbortRef.current === controller

    try {
      // 서버가 알려준 현재 예약이 로컬 기록보다 우선한다.
      if (
        pendingSubmissionId &&
        job?.submissionId !== pendingSubmissionId
      ) {
        job = await restoreSubmissionJob({
          api: battleApi,
          matchId: liveMatchId,
          submissionId: pendingSubmissionId,
          signal: controller.signal,
        })

      } else if (job?.restored && job.submissionId) {
        job = await restoreSubmissionJob({
          api: battleApi,
          matchId: liveMatchId,
          submissionId: job.submissionId,
          signal: controller.signal,
        })
      }

      if (!active()) return

      if (!job) {
        try {
          job = createSubmissionJob({
            matchId: liveMatchId,
            code,
          })
        } catch {
          setMessage('Python 코드를 확인해 주세요.')
          return
        }
      }

      liveJobRef.current = job

      // 네트워크 요청 전에 UUID와 원본 코드를 보존한다.
      saveSubmissionJob(liveMemberId, job)

      const result = await advanceLiveSubmission({
        api: battleApi,
        job,
        runnerWindow: iframeRef.current?.contentWindow,
        signal: controller.signal,

        onState: () => {
          if (active()) {
            saveSubmissionJob(liveMemberId, job)
            onSubmissionState?.()
          }
        },

        onProgress: ({ completed, total }) => {
          if (active()) {
            setMessage(
              `공식 채점 중... (${completed}/${total})`,
            )
          }
        },
      })

      if (!active()) return

      liveJobRef.current = null

      removeSavedSubmission(
        liveMemberId,
        liveMatchId,
      )

      setRetryLive(false)

      const status = result.judge_status

      if (status === 'ACCEPTED') {
        setLiveAccepted(true)

        // 서버 정답 판정과 경기 승패 판정은 별개다.
        setMessage(
          '정답 제출 완료! 서버의 경기 결과를 기다려 주세요.',
        )
      } else if (
        status === 'SYSTEM_ERROR' ||
        status === 'CANCELLED'
      ) {
        setMessage(
          '채점이 종료되었습니다. 제출 기회는 차감되지 않았습니다.',
        )
      } else {
        const label =
          JUDGE_LABELS[status] || '채점 완료'

        const count =
          Number.isInteger(result.passed_count) &&
          Number.isInteger(result.total_count)
            ? ` (${result.passed_count}/${result.total_count} 통과)`
            : ''

        setMessage(label + count)
      }

      onSubmissionState?.()

    } catch (error) {
      if (!active()) return

      if (
        isDefiniteRejection(error, job) ||
        error?.status === 404
      ) {
        liveJobRef.current = null

        removeSavedSubmission(
          liveMemberId,
          liveMatchId,
        )

        setRetryLive(false)
        setMessage(getSubmissionError(error))
      } else {
        // 결과를 모르는 상태에서 신규 UUID를 만들지 않는다.
        setRetryLive(true)

        setMessage(
          getSubmissionError(error) +
          ' 기존 제출 결과를 다시 확인해 주세요.',
        )
      }

      onSubmissionState?.()

    } finally {
      if (judgeAbortRef.current === controller) {
        judgeAbortRef.current = null

        setBusy(false)
        setJudging(false)
      }
    }
  }

  async function handleSubmit() {
    if (live) {
      return handleLiveSubmit()
    }
    if (
      !allowDemoSubmit ||
      !import.meta.env.DEV ||
      !ready ||
      busy ||
      expired ||
      demoPassed ||
      attempts <= 0 ||
      Date.now() >= endsAt ||
      pendingRef.current ||
      judgeAbortRef.current
    ) {
      return
    }

    if (!code.trim()) {
      setMessage('Python 코드를 입력해 주세요.')
      return
    }

    const controller = new AbortController()

    judgeAbortRef.current = controller

    setBusy(true)
    setJudging(true)
    setMessage('전체 테스트 케이스 채점 중...')

    try {
      const {
        buildDemoCases,
        evaluateDemoReport,
      } = await import('../runtime/demoJudge')

      if (
        controller.signal.aborted ||
        judgeAbortRef.current !== controller
      ) {
        return
      }

      const cases = buildDemoCases(
        difficulty,
        examples,
      )

      const report = await runBrowserJudge({
        runnerWindow: iframeRef.current?.contentWindow,
        requestId: crypto.randomUUID(),
        code,
        cases,
        signal: controller.signal,

        onProgress: ({ completed, total }) => {
          if (
            !controller.signal.aborted &&
            judgeAbortRef.current === controller
          ) {
            setMessage(
              `전체 테스트 케이스 채점 중... (${completed}/${total})`,
            )
          }
        },

        timeoutMs: Math.min(
          180000,
          Math.max(1, endsAt - Date.now()),
        ),
      })

      if (
        controller.signal.aborted ||
        judgeAbortRef.current !== controller ||
        Date.now() >= endsAt
      ) {
        return
      }

      const verdict = evaluateDemoReport(
        cases,
        report,
      )

      if (verdict.charge_attempt) {
        onAttemptUsed?.()
      }

      if (verdict.judge_status === 'ACCEPTED') {
        setDemoPassed(true)

        // 전체 테스트 통과 즉시 경기 종료
        onAccepted?.({
          code,
          usedAttempts: 3 - attempts + 1,
        })

        return
      }

      setMessage(
        `${JUDGE_LABELS[verdict.judge_status]} ` +
        `(${verdict.passed_count}/${verdict.total_count} 통과)`,
      )
    } catch {
      if (
        !controller.signal.aborted &&
        judgeAbortRef.current === controller
      ) {
        setMessage(
          '채점 환경 오류입니다. 제출 기회는 차감되지 않습니다.',
        )
      }
    } finally {
      if (judgeAbortRef.current === controller) {
        judgeAbortRef.current = null

        setBusy(false)
        setJudging(false)
      }
    }
  }

  function handleRun() {
    if (
      !runtimeEnabled ||
      judgeAbortRef.current ||
      !ready ||
      busy ||
      expired ||
      Date.now() >= endsAt ||
      pendingRef.current
    ) {
      return
    }

    if (!code.trim()) {
      setMessage('Python 코드를 입력해 주세요.')
      return
    }

    const inputs = mode === 'public'
      ? examples.map(example => example.input)
      : [stdin]

    const requestId = crypto.randomUUID()

    pendingRef.current = {
      id: requestId,
      mode,
      count: inputs.length,

      expected: examples.map(
        example => example.output,
      ),
    }

    setBusy(true)

    if (mode === 'public') {
      setResults([])
    } else {
      setCustomResult(null)
    }

    setMessage('Python 코드 실행 중...')

    const sent = post('run', {
      requestId,
      code,
      inputs,
    })

    if (!sent) {
      clearPending()

      setBusy(false)
      setMessage('실행 서버에 연결하지 못했습니다.')

      return
    }

    // iframe 무응답 및 게임 종료에 대비한 시간 제한
    timerRef.current = window.setTimeout(() => {
      stopExecution('실행 대기 시간이 초과되었습니다.')
    }, Math.min(
      200000,
      Math.max(1, endsAt - Date.now()),
    ))
  }

  const passedCount = results.filter(
    result => result.passed,
  ).length

  return (
    <section className={styles.consolePanel}>
      <iframe
        ref={iframeRef}
        src={
          runtimeEnabled
            ? `${RUNNER_ORIGIN}/bridge.html`
            : undefined
        }
        title="Python 실행 환경"
        sandbox="allow-scripts allow-same-origin"
        referrerPolicy="no-referrer"
        hidden
        tabIndex={-1}
        onLoad={() => post('ping')}
      />

      <header className={styles.consoleHeader}>
        <h2>실행 결과</h2>

        <span
          className={
            ready
              ? styles.runtimeConnected
              : styles.runtimeDisconnected
          }
        >
          {ready ? '● 서버 연결 완료' : '● 연결 대기'}
        </span>
      </header>

      <div
        className={styles.runTabs}
        role="group"
        aria-label="실행 방식"
      >
        <button
          type="button"
          aria-pressed={mode === 'public'}
          className={
            mode === 'public'
              ? styles.runTabActive
              : styles.runTab
          }
          disabled={busy}
          onClick={() => setMode('public')}
        >
          공개 테스트 케이스
        </button>

        <button
          type="button"
          aria-pressed={mode === 'custom'}
          className={
            mode === 'custom'
              ? styles.runTabActive
              : styles.runTab
          }
          disabled={busy}
          onClick={() => setMode('custom')}
        >
          사용자 정의 입력
        </button>
      </div>

      {mode === 'public' && (
        <>
          <div className={styles.testCases}>
            {examples.map((example, index) => {
              const result = results[index]

              return (
                <details
                  key={index}
                  className={styles.testCaseDetail}
                >
                  <summary>
                    <span>
                      테스트 케이스 {index + 1}
                    </span>

                    <strong
                      className={
                        !result
                          ? styles.testPending
                          : result.passed
                            ? styles.testPassed
                            : styles.testFailed
                      }
                    >
                      {!result
                        ? busy
                          ? '실행 중'
                          : '실행 대기'
                        : result.passed
                          ? '✓ 통과'
                          : result.status === 'ok'
                            ? '✕ 실패'
                            : STATUS_LABELS[result.status]}
                    </strong>
                  </summary>

                  <div className={styles.caseContent}>
                    <small>입력값</small>
                    <pre>{example.input}</pre>

                    <small>기대 출력값</small>
                    <pre>{example.output}</pre>

                    <small>실제 출력값</small>
                    <pre>
                      {result
                        ? result.stdout || '(출력 없음)'
                        : '실행 대기'}
                    </pre>

                    {result?.stderr && (
                      <pre>{result.stderr}</pre>
                    )}

                    {result?.error && (
                      <pre>{result.error}</pre>
                    )}
                  </div>
                </details>
              )
            })}
          </div>

          {results.length > 0 && (
            <strong
              className={
                passedCount === examples.length
                  ? styles.testPassed
                  : styles.testFailed
              }
            >
              {passedCount} / {examples.length} 통과
            </strong>
          )}
        </>
      )}

      {mode === 'custom' && (
        <div className={styles.customInputPanel}>
          <label htmlFor="battle-custom-stdin">
            표준 입력 (stdin)
          </label>

          <textarea
            id="battle-custom-stdin"
            className={styles.customInput}
            value={stdin}
            onChange={event =>
              setStdin(event.target.value)
            }
            placeholder="예: 3 5"
            maxLength={16000}
            disabled={busy || expired}
            rows={4}
            spellCheck={false}
          />

          {customResult && (
            <div className={styles.caseContent}>
              <small>표준 출력 (stdout)</small>

              <pre>
                {customResult.stdout || '(출력 없음)'}
              </pre>

              {customResult.stderr && (
                <>
                  <small>표준 오류 (stderr)</small>
                  <pre>{customResult.stderr}</pre>
                </>
              )}

              {customResult.error && (
                <pre>{customResult.error}</pre>
              )}
            </div>
          )}
        </div>
      )}

      <div
        className={styles.output}
        role="status"
      >
        {expired && !live
          ? '제한 시간이 종료되었습니다.'
          : message}
      </div>

      <div className={styles.actions}>
        {busy ? (
          <button
            type="button"
            className={styles.stopButton}
            disabled={judging}
            onClick={() => stopExecution()}
          >
            {judging ? '채점 진행 중...' : '■ 실행 중지'}
          </button>
        ) : (
          <button
            type="button"
            className={styles.runButton}
            disabled={
              !ready ||
              expired ||
              !runtimeEnabled
            }
            onClick={handleRun}
          >
            ▶ 코드 실행
          </button>
        )}

        <button
          type="button"
          className={styles.submitButton}
          disabled={
            live
              ? !runtimeEnabled || !ready || !canSubmitLive({
                  player: playerProgress,
                  ready,
                  busy,
                  expired,
                  retry: recovering,
                  accepted: liveAccepted,
                })
              : !allowDemoSubmit ||
                !import.meta.env.DEV ||
                !ready ||
                busy ||
                expired ||
                demoPassed ||
                attempts <= 0
          }
          onClick={handleSubmit}
        >
          {live
            ? getLiveSubmitLabel({
                player: playerProgress,
                busy: judging,
                retry: recovering,
                expired,
                accepted: liveAccepted,
              })
            : !allowDemoSubmit
              ? '공식 제출 연동 예정'
            : judging
              ? '채점 중...'
            : demoPassed
              ? '정답 제출 완료'
              : `정답 제출 (${attempts}/3)`}
        </button>
      </div>

      <small className={styles.actionNotice}>
        일반 실행은 제출 기회를 차감하지 않습니다.
      </small>
    </section>
  )
}
