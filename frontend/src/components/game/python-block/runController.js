import { isOrderOf, moveBlock, sameOrder } from './blockOrder.js'
import { localDeadline, remainingAt } from './countdown.js'
import { describeError } from './errors.js'

// 응답을 받지 못한 제출을 같은 request_id·같은 배열로 자동 재전송하는 간격. 이후에는 버튼으로만 재전송한다.
export const RESEND_DELAYS_MS = [1000, 3000]
// 마감 후 서버 상태 확인 간격. 모두 쓰면 자동 확인을 멈추고 버튼을 보여준다.
export const EXPIRY_CHECK_DELAYS_MS = [300, 1000, 2000, 4000]
// 화면으로 돌아왔을 때 서버와 다시 맞추는 최소 간격
export const RESYNC_INTERVAL_MS = 5000

const TERMINAL = new Set(['CLEARED', 'FAILED', 'EXPIRED', 'ABANDONED'])
export const isTerminal = (run) => TERMINAL.has(run?.run_status)

const INITIAL = Object.freeze({
  phase: 'loading', // loading | playing | finished | none | error | session
  run: null,
  order: [],
  deadline: null, // performance.now() 기준 마감 시각
  expired: false, // 화면 타이머가 0이 됨(최종 판정은 서버)
  busy: null, // submit | abandon | check
  pending: null, // 결과를 아직 확인하지 못한 제출 { requestId, order }
  needsCheck: false, // 서버 상태를 확인하기 전까지 제출을 잠근다
  lastWrong: null, // 마지막으로 오답이 확인된 순서
  feedback: null, // { tone: 'wrong' | 'info' | 'error', text }
  finishedRunId: null,
  error: null,
})

/**
 * 진행 중인 경기 하나의 상태를 관리한다(React와 무관한 순수 로직).
 * - 화면 전환은 항상 서버가 준 run.run_status만 기준으로 한다.
 * - 화면을 떠나면(disconnect) 타이머와 응답 처리를 멈출 뿐 경기를 포기하지 않는다.
 * - epoch가 다른 응답과 더 오래된 server_now의 응답은 버린다.
 * - 결과를 모르는 제출은 보내기 전에 저장하고, 새로고침하면 같은 request_id와 배열로 이어서 확인한다.
 */
export function createRunController({
  api,
  createDrafts,
  requestId,
  now = () => performance.now(),
  schedule = (fn, ms) => setTimeout(fn, ms),
  cancel = (id) => clearTimeout(id),
}) {
  let state = INITIAL
  let epoch = 0
  let connected = false
  let abortLoad = null
  let drafts = null
  let serverNow = -Infinity
  let lastSync = -Infinity
  let expiryChecks = 0
  let expiryTimer = null
  let resendTimer = null
  let resends = 0
  const listeners = new Set()

  const set = (patch) => {
    state = { ...state, ...patch }
    listeners.forEach((listener) => listener())
  }
  const stopTimers = () => {
    cancel(expiryTimer)
    cancel(resendTimer)
    expiryTimer = null
    resendTimer = null
  }
  const alive = (token) => connected && token === epoch

  /** 서버의 최신 경기 상태를 반영한다. 늦게 도착한 이전 응답이면 false. */
  function applyRun(run) {
    if (state.run && run.run_id !== state.run.run_id) return false
    if (isTerminal(state.run)) return false
    const at = Date.parse(run.server_now)
    if (!isTerminal(run) && at < serverNow) return false
    serverNow = at
    lastSync = now()
    if (isTerminal(run)) {
      stopTimers()
      drafts?.remove(run.run_id)
      set({ run, phase: 'finished', finishedRunId: run.run_id, pending: null, busy: null, needsCheck: false })
      return true
    }
    set({ phase: 'playing', run, deadline: localDeadline(run, now()), expired: false, needsCheck: false })
    watchDeadline()
    return true
  }

  function fail(error) {
    const info = describeError(error)
    if (info?.session) {
      stopTimers()
      set({ phase: 'session', busy: null })
    }
    return info
  }

  // ------------------------------------------------------------------ 타이머
  /** 화면 타이머가 끝나는 순간에만 한 번 깨어난다. 매초 서버를 부르지 않는다. */
  function watchDeadline() {
    cancel(expiryTimer)
    const left = remainingAt(state.deadline, now())
    if (left > 0) {
      expiryTimer = schedule(() => {
        if (remainingAt(state.deadline, now()) > 0) watchDeadline()
        else onDeadline()
      }, left)
      if (left > 2000) expiryChecks = 0
    } else onDeadline()
  }

  function onDeadline() {
    set({ expired: true })
    const delay = EXPIRY_CHECK_DELAYS_MS[expiryChecks]
    if (delay === undefined) {
      set({ needsCheck: true, feedback: { tone: 'info', text: '경기 종료를 확인하고 있어요. 잠시 후 상태를 다시 확인해주세요.' } })
      return
    }
    expiryChecks += 1
    const token = epoch
    cancel(expiryTimer)
    expiryTimer = schedule(async () => {
      if (!alive(token) || state.phase !== 'playing') return
      if (await refresh() === 'failed' && alive(token) && state.phase === 'playing') onDeadline()
    }, delay)
  }

  // --------------------------------------------------------------- 상태 확인
  /** 반환: ok | stale | failed */
  async function refresh() {
    const token = epoch
    const runId = state.run.run_id
    try {
      const run = await api.run(runId)
      if (!alive(token)) return 'stale'
      return applyRun(run) ? 'ok' : 'stale'
    } catch (error) {
      if (!alive(token)) return 'stale'
      fail(error)
      return 'failed'
    }
  }

  /** 사용자가 '상태 확인'을 눌렀을 때 */
  async function check() {
    if (state.phase !== 'playing' || state.busy) return
    const token = epoch
    expiryChecks = 0
    set({ busy: 'check' })
    const result = await refresh()
    if (!alive(token) || state.phase !== 'playing') return
    set({
      busy: null,
      feedback: result === 'failed'
        ? { tone: 'error', text: '경기 상태를 확인하지 못했어요. 연결을 확인하고 다시 눌러주세요.' }
        : null,
    })
  }

  /** 탭 복귀·네트워크 복구 때 서버 시간과 다시 맞춘다. 실패해도 화면 타이머는 계속 흐른다. */
  function resync() {
    if (!connected || state.phase !== 'playing' || state.busy) return
    if (now() - lastSync < RESYNC_INTERVAL_MS) return
    lastSync = now()
    void refresh()
  }

  // ------------------------------------------------------------------- 제출
  const canEdit = () => state.phase === 'playing' && !state.busy && !state.pending && !state.expired
  const canSubmit = () => canEdit() && !state.needsCheck && !sameOrder(state.order, state.lastWrong)

  function move(from, to) {
    if (!canEdit()) return false
    const order = moveBlock(state.order, from, to)
    if (order === state.order) return false
    set({ order, feedback: null })
    drafts?.save(state.run.run_id, order)
    return true
  }

  function submit() {
    if (!canSubmit()) return Promise.resolve()
    resends = 0
    const pending = Object.freeze({ requestId: requestId(), order: Object.freeze([...state.order]) })
    drafts?.savePending(state.run.run_id, pending) // 보내기 전에 저장해야 응답 전 새로고침도 복구된다
    set({ pending, feedback: null })
    return send()
  }

  /** 결과를 모르는 제출을 같은 request_id와 같은 배열로 다시 보낸다. */
  function resend() {
    if (state.phase !== 'playing' || !state.pending || state.busy) return Promise.resolve()
    cancel(resendTimer)
    return send()
  }

  async function send() {
    const token = epoch
    const { pending } = state
    const runId = state.run.run_id
    set({ busy: 'submit' })
    try {
      const response = await api.submit(runId, pending)
      if (!alive(token) || state.phase !== 'playing') return
      drafts?.removePending(runId)
      set({ busy: null, pending: null, lastWrong: response.correct ? state.lastWrong : [...pending.order] })
      applyRun(response.run)
      if (state.phase === 'playing') set({ feedback: submissionFeedback(response, state.run) })
    } catch (error) {
      if (!alive(token) || state.phase !== 'playing') return
      const info = fail(error)
      if (state.phase !== 'playing') return
      if (!info || info.uncertain) return keepPending(token)
      if ([403, 404, 429].includes(info.status)) {
        // 이번 전송은 처리되지 않았지만 앞선 전송이 처리됐을 수 있다. 결과를 확인할 때까지 같은 제출을 유지한다
        set({ busy: null, feedback: { tone: 'info', text: info.message } })
        return
      }
      await settleRejected(info, token)
    }
  }

  /** 응답 유실: 실패로 단정하지 않는다. 같은 제출을 유지하고 정해진 횟수만 자동 재전송한다. */
  function keepPending(token) {
    const delay = RESEND_DELAYS_MS[resends]
    set({
      busy: null,
      feedback: {
        tone: 'info',
        text: delay === undefined
          ? '제출 결과를 확인하지 못했어요. 다시 보내도 제출 기회가 두 번 줄지 않아요.'
          : '제출 결과를 확인하고 있어요. 잠시만 기다려주세요.',
      },
    })
    if (delay === undefined) return
    resends += 1
    resendTimer = schedule(() => { if (alive(token)) void resend() }, delay)
  }

  /** 서버가 분명히 거절한 제출: 새 제출로 넘어갈 수 있게 정리하고 실제 경기 상태를 다시 읽는다. */
  async function settleRejected(info, token) {
    drafts?.removePending(state.run.run_id)
    set({ pending: null, busy: 'check' })
    const result = await refresh()
    if (!alive(token) || state.phase !== 'playing') return
    const order = isOrderOf(state.order, state.run.problem.blocks)
      ? state.order
      : state.run.problem.blocks.map((block) => block.id)
    set({ busy: null, order, needsCheck: result === 'failed', feedback: { tone: 'error', text: info.message } })
  }

  // ------------------------------------------------------------------- 포기
  async function abandon() {
    if (state.phase !== 'playing' || state.busy) return
    const token = epoch
    cancel(resendTimer)
    set({ busy: 'abandon', feedback: null })
    try {
      const run = await api.abandon(state.run.run_id)
      if (alive(token)) applyRun(run)
    } catch (error) {
      if (!alive(token)) return
      const info = fail(error)
      if (state.phase !== 'playing') return
      // 이미 끝났거나 처리 여부를 모르면 서버 상태로 확인한다
      const result = await refresh()
      if (!alive(token) || state.phase !== 'playing') return
      set({
        needsCheck: result === 'failed',
        feedback: { tone: 'error', text: info?.uncertain ? '포기 처리를 확인하지 못했어요. 다시 시도해주세요.' : info?.message },
      })
    }
    if (alive(token) && state.phase === 'playing') set({ busy: null })
  }

  // --------------------------------------------------------------- 연결·복구
  /**
   * 화면에 들어올 때마다 서버의 경기로 복원한다. 새 경기는 만들지 않는다.
   * runId가 있으면 그 경기를 조회하므로 이미 끝난 경기도 결과로 이어진다. 없으면 현재 경기를 찾는다.
   */
  async function connect(runId = null) {
    connected = true
    const token = ++epoch
    stopTimers()
    abortLoad?.abort()
    abortLoad = new AbortController()
    serverNow = -Infinity
    expiryChecks = 0
    resends = 0
    state = INITIAL
    set({})
    try {
      const [{ run, expired_run_id: expiredRunId }, storage] = await Promise.all([
        runId === null
          ? api.current(abortLoad.signal)
          : api.run(runId, abortLoad.signal).then((found) => ({ run: found, expired_run_id: null })),
        createDrafts(),
      ])
      if (!alive(token)) return
      drafts = storage
      if (!run) {
        if (expiredRunId) drafts?.remove(expiredRunId)
        set(expiredRunId ? { phase: 'finished', finishedRunId: expiredRunId } : { phase: 'none' })
        return
      }
      if (isTerminal(run)) {
        applyRun(run)
        return
      }
      if (drafts?.hasUnverifiedPending(run.run_id)) {
        set({ phase: 'error', error: { message: '앞서 보낸 제출을 확인하려면 회원 정보가 필요해요. 다시 시도해주세요.' } })
        return
      }
      const { blocks } = run.problem
      drafts?.keepOnly(run.run_id)
      const pending = drafts?.loadPending(run.run_id, blocks) ?? null
      const order = pending?.order ?? drafts?.load(run.run_id, blocks) ?? blocks.map((block) => block.id)
      state = { ...state, order, pending } // 화면 알림은 applyRun이 한 번에 한다
      applyRun(run)
      if (pending) {
        set({ feedback: { tone: 'info', text: '앞서 보낸 제출의 결과를 확인하고 있어요. 잠시만 기다려주세요.' } })
        void send()
      }
    } catch (error) {
      if (!alive(token)) return
      const info = fail(error)
      if (state.phase !== 'session') set({ phase: 'error', error: info })
    }
  }

  function disconnect() {
    connected = false
    epoch += 1
    stopTimers()
    abortLoad?.abort()
  }

  return {
    getState: () => state,
    subscribe(listener) {
      listeners.add(listener)
      return () => listeners.delete(listener)
    },
    remaining: () => remainingAt(state.deadline, now()),
    canEdit,
    canSubmit,
    connect,
    disconnect,
    move,
    submit,
    resend,
    abandon,
    check,
    resync,
  }
}

/** 재전송 응답(replayed)은 이전 제출의 결과이므로 현재 경기 상태와 나눠서 안내한다. */
export function submissionFeedback({ correct, replayed, attempt_no: attemptNo }, run) {
  if (correct) return { tone: 'info', text: '정답으로 확인됐어요. 경기 상태를 불러오고 있어요.' }
  const left = `남은 제출 기회는 ${run.remaining_attempts}번이에요.`
  return {
    tone: 'wrong',
    text: replayed
      ? `앞서 보낸 ${attemptNo}번째 제출은 오답이었어요. ${left}`
      : `아직 순서가 맞지 않아요. ${left}`,
  }
}
