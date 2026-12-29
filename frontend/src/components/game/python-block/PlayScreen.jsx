import { useEffect, useRef, useState, useSyncExternalStore } from 'react'

import { requestId } from '../linux/ids'
import BlockList from './BlockList'
import HintPanel from './HintPanel'
import { hintMode } from './hints'
import { codeShuffleApi, fetchMemberId } from './codeShuffleApi'
import { formatClock, timeGauge } from './countdown'
import { createDraftStorage } from './draftStorage'
import { modeLabel } from './labels'
import { createRunController } from './runController'
import { ErrorBox, Loading } from './ui'
import styles from './codeShuffle.module.css'

const createController = () => createRunController({
  api: codeShuffleApi,
  createDrafts: async () => createDraftStorage(await fetchMemberId()),
  requestId,
})

export default function PlayScreen({ go, onSession, notice, runId }) {
  const [controller] = useState(createController)
  const state = useSyncExternalStore(controller.subscribe, controller.getState, controller.getState)
  const [confirming, setConfirming] = useState(false)
  const { phase, finishedRunId } = state
  const loadedRunId = phase === 'playing' ? state.run.run_id : null

  // 이미 열린 경기의 번호가 주소에 반영된 것이면 다시 불러오지 않는다
  useEffect(() => {
    if (runId === null || runId !== controller.getState().run?.run_id) void controller.connect(runId)
  }, [controller, runId])

  // run이 없는 기존 주소로 들어왔으면 확인한 경기 번호를 주소에 남겨, 끝난 뒤 새로고침해도 결과를 찾게 한다
  useEffect(() => {
    if (runId === null && loadedRunId) go('play', { runId: loadedRunId }, { replace: true, state: { notice } })
  }, [runId, loadedRunId, go, notice])

  useEffect(() => {
    const onReturn = () => { if (document.visibilityState === 'visible') controller.resync() }
    document.addEventListener('visibilitychange', onReturn)
    window.addEventListener('pageshow', onReturn)
    window.addEventListener('online', onReturn)
    return () => {
      document.removeEventListener('visibilitychange', onReturn)
      window.removeEventListener('pageshow', onReturn)
      window.removeEventListener('online', onReturn)
      controller.disconnect() // 화면을 떠날 뿐이며 포기 요청은 보내지 않는다
    }
  }, [controller])

  // 뒤로 가기로 끝난 경기의 빈 플레이 화면에 돌아오지 않도록 현재 주소를 바꿔 연다
  useEffect(() => {
    if (phase === 'finished') go('result', { runId: finishedRunId }, { replace: true })
    else if (phase === 'none') go('start', {}, { replace: true, state: { notice: 'NO_RUN' } })
    else if (phase === 'session') onSession()
  }, [phase, finishedRunId, go, onSession])

  if (phase === 'error') {
    return (
      <section className="pq-card">
        <h2>경기를 불러오지 못했어요</h2>
        <ErrorBox message={state.error?.message} onRetry={() => controller.connect(runId)} />
        <div><button type="button" onClick={() => go('start')}>게임 메인</button></div>
      </section>
    )
  }
  if (phase !== 'playing') {
    return <Loading>{phase === 'finished' ? '결과를 불러오는 중...' : '경기를 불러오는 중...'}</Loading>
  }

  return (
    <PlayView
      onSession={onSession}
      routeRunId={runId}
      state={state}
      controller={controller}
      confirming={confirming}
      setConfirming={setConfirming}
      notice={notice === 'RESUMED' ? '진행 중이던 경기를 이어서 열었어요.' : ''}
    />
  )
}

export function PlayView({ state, controller, confirming, setConfirming, notice, onSession, routeRunId }) {
  const { run, order, busy, pending, expired, needsCheck, feedback } = state
  const { problem } = run
  const mode = hintMode(run)
  // 편집은 되는데 제출만 막힌 경우는 방금 오답이었던 순서 그대로일 때뿐이다
  const repeated = controller.canEdit() && !needsCheck && !controller.canSubmit()
  const sendingLabel = feedback ? '제출 결과 확인 중...' : '제출하는 중...'

  return (
    <section className={styles.play} aria-labelledby="code-shuffle-problem">
      <div className={styles.status}>
        <span className={styles.badges}>
          <span className={styles.badge} data-difficulty={run.difficulty}>{run.difficulty}</span>
          <span className={run.is_ranked ? styles.badgeRanked : styles.badge}>{modeLabel(run.is_ranked)}</span>
        </span>
        <Clock controller={controller} expired={expired} limit={run.time_limit_ms} />
        <span className={styles.meter}>
          <span>남은 제출</span>
          <strong>{run.remaining_attempts}<small> / {run.max_attempts}</small></strong>
          <span className={styles.chances} aria-hidden="true">
            {Array.from({ length: run.max_attempts }, (_, index) => (
              <span key={index} data-available={index < run.remaining_attempts} />
            ))}
          </span>
        </span>
      </div>

      <div className={styles.problem}>
        <h2 id="code-shuffle-problem">{problem.title}</h2>
        <p>{problem.description}</p>
        {notice && <p className={styles.muted} role="status">{notice}</p>}
      </div>

      {mode && !expired && (routeRunId == null || routeRunId === run.run_id) && (
        <HintPanel
          key={`${run.run_id}-${mode}`}
          runId={run.run_id}
          guide={mode === 'guide'}
          compactClock={<Clock controller={controller} compact />}
          blocked={Boolean(busy || pending || needsCheck)}
          controller={controller}
          onSession={onSession}
        />
      )}
      <BlockList blocks={problem.blocks} order={order} disabled={!controller.canEdit()} onMove={controller.move} />

      {/* 블록이 많아도 제출 버튼과 처리 결과가 화면 아래에 남도록 함께 고정한다 */}
      <div className={styles.dock}>
        <div className={styles.feedback} aria-live="polite">
          {expired && !needsCheck
            ? <p data-tone="info">시간이 끝났어요. 결과를 확인하고 있어요.</p>
            : feedback && (
              <p data-tone={feedback.tone}>
                {feedback.tone === 'wrong' && <strong>오답 · </strong>}
                {feedback.text}
              </p>
            )}
        </div>
        <div className={styles.playActions}>
          <button type="button" disabled={Boolean(busy)} onClick={() => setConfirming(true)}>포기하기</button>
          {needsCheck && (
            <button type="button" disabled={Boolean(busy)} onClick={controller.check}>
              {busy === 'check' ? '확인하는 중...' : '경기 상태 확인'}
            </button>
          )}
          {pending ? (
            <button type="button" className="pq-primary" disabled={Boolean(busy)} onClick={controller.resend}>
              {busy === 'submit' ? sendingLabel : '같은 제출 다시 보내기'}
            </button>
          ) : (
            <button type="button" className="pq-primary" disabled={!controller.canSubmit()} onClick={controller.submit}>
              {repeated ? '순서를 바꾼 뒤 제출' : '정답 제출'}
            </button>
          )}
        </div>
      </div>

      {confirming && (
        <AbandonConfirm
          ranked={run.is_ranked}
          busy={busy}
          onCancel={() => setConfirming(false)}
          onConfirm={() => {
            setConfirming(false)
            void controller.abandon()
          }}
        />
      )}
    </section>
  )
}

export function AbandonConfirm({ ranked, busy, onCancel, onConfirm }) {
  const dialog = useRef(null)
  useEffect(() => { dialog.current?.showModal() }, [])

  return (
    <dialog ref={dialog} className={styles.confirm} aria-labelledby="code-shuffle-abandon" onClose={onCancel}>
      <h2 id="code-shuffle-abandon">경기를 포기할까요?</h2>
      <p>
        {ranked
          ? '공식 도전 기회를 쓴 것으로 기록되고, 이 문제는 연습으로만 다시 풀 수 있어요.'
          : '이 연습 경기가 포기로 기록돼요.'}
      </p>
      <div className={styles.actions}>
        <button type="button" onClick={onCancel}>계속 풀기</button>
        <button type="button" className={styles.danger} disabled={Boolean(busy)} onClick={onConfirm}>포기하기</button>
      </div>
    </dialog>
  )
}

/** 화면 표시만 갱신하고 서버는 호출하지 않는다. */
function Clock({ controller, expired, limit, compact = false }) {
  const [left, setLeft] = useState(() => controller.remaining())

  useEffect(() => {
    if (expired) return undefined
    const shortScreen = compact ? window.matchMedia('(max-height: 520px)') : null
    let interval
    function sync() {
      clearInterval(interval)
      if (shortScreen && !shortScreen.matches) return
      const tick = () => setLeft(controller.remaining())
      tick()
      interval = setInterval(tick, 200)
    }
    sync()
    shortScreen?.addEventListener('change', sync)
    return () => {
      clearInterval(interval)
      shortScreen?.removeEventListener('change', sync)
    }
  }, [controller, expired, compact])

  if (compact) return <span aria-hidden="true" className={styles.hintClock}>남은 시간 {formatClock(left)}</span>

  const shown = expired ? 0 : left
  const urgent = shown <= 10_000
  let warning = ''
  if (!expired && urgent) warning = '10초 남았어요'
  else if (!expired && shown <= 30_000) warning = '30초 남았어요'

  const { ratio, level } = timeGauge(shown, limit)

  return (
    <>
      <span className={styles.meter} data-urgent={urgent || undefined}>
        <span>{expired ? '시간 종료' : urgent ? '마감 임박' : '남은 시간'}</span>
        <strong role="timer" aria-label="남은 시간">{formatClock(shown)}</strong>
        <span className={styles.srOnly} aria-live="polite">{warning}</span>
      </span>
      {/* 숫자와 같은 정보를 그림으로 보여주므로 화면 낭독기에는 숨긴다 */}
      <span className={styles.gauge} data-level={level} aria-hidden="true">
        <span style={{ transform: `scaleX(${ratio.toFixed(4)})` }} />
      </span>
    </>
  )
}
