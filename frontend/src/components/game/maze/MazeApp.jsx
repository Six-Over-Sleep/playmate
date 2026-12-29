import { useCallback, useEffect, useMemo, useRef, useState } from 'react'

import bank, { DIFFICULTIES } from './bank'
import Board, { Heart, MiniMap } from './Board'
import CodePanel from './CodePanel'
import {
  DIRECTIONS, clearPayload, evaluate, formatSteps, judge, parseLevel, pickProblems, simulate,
} from './maze'
import { mazeApi } from './mazeApi'
import { SOLO_RECORDS_ENABLED, soloRecordsApi } from '../soloRecordsApi'
import { createSoloRound, resolveMazeProblems } from '../soloRound'
import styles from './maze.module.css'

const LEVELS = Object.fromEntries(DIFFICULTIES.map(key => [key, { ...bank.levels[key], ...parseLevel(bank.levels[key]) }]))
const IDLE_MESSAGE = '빈칸을 채우고 실행을 누르면 캐릭터가 코드대로 움직여요.'

// 연출 시간(ms)은 여기 한 곳에서만 정한다. move·bump는 CSS 변수로도 넘겨 캐릭터 이동·흔들림 애니메이션과 같은 값을 쓴다.
const TIMING = {
  move: 190, // 한 칸 이동 (CSS --maze-move)
  bump: 380, // 벽 충돌 흔들림 (CSS --maze-bump)
  missed: 450, // 목표 미도달·정수 아님 안내 후 대기
  heartReset: 300, // 하트 감소 후 구간 시작 칸으로 되돌리기 전
  nextProblem: 650, // 정답 후 다음 문제로 넘어가기 전
  reducedMax: 40, // 움직임 줄이기 설정일 때 최대 대기
}
const MOTION_VARS = { '--maze-move': `${TIMING.move}ms`, '--maze-bump': `${TIMING.bump}ms` }

const reducedMotion = () => typeof window !== 'undefined' && window.matchMedia?.('(prefers-reduced-motion: reduce)').matches
const wait = ms => new Promise(resolve => setTimeout(resolve, reducedMotion() ? Math.min(ms, TIMING.reducedMax) : ms))
const segmentStart = (level, index) => (index === 0 ? level.start : level.targets[index - 1])

function newGame(difficulty, session = null) {
  const level = LEVELS[difficulty]
  return {
    difficulty,
    problems: session ? resolveMazeProblems(level, session.challenge, bank.version, bank.hearts) : pickProblems(level),
    index: 0,
    hearts: bank.hearts,
    pos: level.start,
    trail: [],
    solved: [],
    events: [],
    matchId: session?.match_id ?? null,
  }
}

export default function MazeApp({ onUnauthorized }) {
  const [progress, setProgress] = useState({ status: 'loading', items: {} })
  const [game, setGame] = useState(null)
  const [input, setInput] = useState('')
  const [output, setOutput] = useState([{ text: IDLE_MESSAGE }])
  const [hint, setHint] = useState(false)
  const [busy, setBusy] = useState(false)
  const [bump, setBump] = useState(false)
  const [dialog, setDialog] = useState(null)
  const inputRef = useRef(null)
  const dialogRef = useRef(null)
  const alive = useRef(true)
  const round = useMemo(() => createSoloRound(soloRecordsApi.maze), [])
  const [startState, setStartState] = useState({ phase: 'idle' })
  const startLock = useRef(false)
  const runLock = useRef(false)
  const finishLock = useRef(false)

  // StrictMode(개발)는 마운트→해제→재마운트하므로 마운트 때마다 다시 true로 둔다.
  useEffect(() => {
    alive.current = true
    return () => { alive.current = false; round.reset() }
  }, [round])

  // 진행 현황은 화면에 들어올 때 한 번만 읽고, 이후에는 클리어 응답으로 갱신한다.
  useEffect(() => {
    const controller = new AbortController()
    mazeApi.progress(controller.signal)
      .then(data => setProgress({
        status: 'ready',
        items: Object.fromEntries(data.difficulties.map(d => [d.difficulty, d])),
      }))
      .catch(error => {
        if (error.name === 'AbortError') return
        if (error.status === 401) onUnauthorized?.()
        setProgress({ status: 'error', items: {}, message: error.message })
      })
    return () => controller.abort()
  }, [onUnauthorized])

  useEffect(() => {
    if (dialog && dialog.state !== 'sending') {
      dialogRef.current?.querySelector('button')?.focus()
    }
  }, [dialog])

  const startLevel = useCallback(async (difficulty, untracked = false) => {
    if (startLock.current || runLock.current || finishLock.current) return
    startLock.current = true
    // A retry from the result dialog starts a new round. A retry after a start error reuses its UUID.
    if (game || untracked) round.reset()
    setGame(null)
    setDialog(null)
    setStartState({ phase: 'starting', difficulty })
    try {
      const session = SOLO_RECORDS_ENABLED && !untracked ? await round.start({ difficulty }) : null
      if (!alive.current) return
      if (session && session.difficulty !== difficulty) {
        round.reset()
        throw new Error('게임 난이도가 변경되었습니다. 다시 시작해주세요.')
      }
      let next
      try { next = newGame(difficulty, session) } catch (error) { round.reset(); throw error }
      setGame(next)
      setInput('')
      setHint(false)
      setBump(false)
      setOutput([{ text: IDLE_MESSAGE }])
      setStartState({ phase: 'idle' })
      requestAnimationFrame(() => inputRef.current?.focus())
    } catch (error) {
      if (!alive.current) return
      if (error.status === 401) onUnauthorized?.()
      setStartState({ phase: 'error', difficulty, message: error.message })
    } finally { startLock.current = false }
  }, [game, round, onUnauthorized])

  const toSelect = useCallback(() => {
    if (startLock.current || runLock.current || finishLock.current) return
    round.reset()
    setGame(null)
    setDialog(null)
    setStartState({ phase: 'idle' })
  }, [round])

  const sendResult = useCallback(async (current, solved, events, success) => {
    if (!alive.current || finishLock.current) return
    const { difficulty, matchId } = current
    const kind = success ? 'clear' : 'fail'
    const context = { kind, difficulty, solved, events, success }
    if (!matchId && !success) {
      setDialog({ ...context, state: 'done' })
      return
    }
    finishLock.current = true
    setDialog({ ...context, state: 'sending' })
    try {
      const saved = matchId ? await round.finish(matchId, { events }) : null
      const result = saved ? { status: saved.details?.reward_status, earned_xp: saved.xp_awarded, recorded: true }
        : await mazeApi.clear(clearPayload(difficulty, solved))
      if (!alive.current) return
      const cleared = saved ? saved.outcome === 'SUCCESS' : success
      setDialog({ ...context, kind: cleared ? 'clear' : 'fail', state: 'done', result })
      if (cleared && result.status !== 'UNAVAILABLE') {
        setProgress(prev => ({
          ...prev,
          items: { ...prev.items, [difficulty]: { ...prev.items[difficulty], difficulty, cleared: true } },
        }))
      }
    } catch (error) {
      if (!alive.current) return
      if (error.status === 401) onUnauthorized?.()
      setDialog({ ...context, state: 'error', message: error.message })
    } finally { finishLock.current = false }
  }, [onUnauthorized, round])

  const loseHeart = useCallback(async (current, events) => {
    const hearts = current.hearts - 1
    setGame(g => ({ ...g, hearts }))
    if (hearts <= 0) {
      await sendResult(current, current.solved, events, false)
      return
    }
    await wait(TIMING.heartReset)
    if (!alive.current) return
    setBump(false)
    setGame(g => ({ ...g, pos: segmentStart(LEVELS[g.difficulty], g.index), trail: [] }))
    requestAnimationFrame(() => inputRef.current?.select())
  }, [sendResult])

  const run = useCallback(async () => {
    if (runLock.current || busy || !game || dialog) return
    const level = LEVELS[game.difficulty]
    const problem = game.problems[game.index]
    const [direction] = level.segments[game.index]
    const result = evaluate(problem, input, bank.candidates)
    if (result.type === 'syntax') {
      setOutput([
        { text: result.message, tone: 'bad' },
        ...(input.trim() ? [{ text: '문법 오류는 하트가 줄지 않아요. 다시 입력해 보세요.' }] : []),
      ])
      return
    }
    // Record normalized answers for both correct and heart-consuming attempts; syntax errors never count.
    const events = [...game.events, { problem_id: problem.id, answer: result.answer }]
    runLock.current = true
    setGame(g => ({ ...g, events }))
    setBusy(true)
    try {
      if (result.type === 'runtime') {
        setOutput([{ text: result.message, tone: 'bad' }, { text: '실행 중 오류가 나서 하트 1개를 잃었어요.', tone: 'bad' }])
        await loseHeart(game, events)
        return
      }
      const from = game.pos
      const sim = simulate(level, from, direction, result.steps, result.integer)
      setOutput([{ text: result.log }, { text: `→ ${DIRECTIONS[direction].label} ${formatSteps(result.steps, result.integer)}칸 이동` }])
      for (const next of sim.path) {
        setGame(g => ({ ...g, pos: next, trail: [...g.trail, g.pos] }))
        await wait(TIMING.move)
        if (!alive.current) return
      }
      const verdict = judge(sim, result.integer, from, level.targets[game.index])
      if (verdict === 'bump') {
        setBump(true)
        await wait(TIMING.bump)
        if (!alive.current) return
        setOutput([{ text: result.log }, { text: '쾅! 벽에 부딪혔어요. 하트 1개를 잃어요.', tone: 'bad' }])
        await loseHeart(game, events)
        return
      }
      if (verdict !== 'correct') {
        const reason = verdict === 'not-integer'
          ? 'steps가 정수가 아니라 움직일 수 없어요. 하트 1개를 잃어요.'
          : '목표 칸에 도착하지 못했어요. 하트 1개를 잃어요.'
        setOutput([{ text: result.log }, { text: reason, tone: 'bad' }])
        await wait(TIMING.missed)
        if (!alive.current) return
        await loseHeart(game, events)
        return
      }
      const solved = [...game.solved, { id: problem.id, answer: result.answer }]
      if (game.index === level.segments.length - 1) {
        setGame(g => ({ ...g, solved, trail: [...g.trail, g.pos] }))
        await sendResult(game, solved, events, true)
        return
      }
      setOutput([{ text: result.log }, { text: '정답! 다음 문제로 넘어가요.', tone: 'good' }])
      await wait(TIMING.nextProblem)
      if (!alive.current) return
      setGame(g => ({ ...g, index: g.index + 1, solved }))
      setInput('')
      setHint(false)
      setOutput([{ text: IDLE_MESSAGE }])
      requestAnimationFrame(() => inputRef.current?.focus())
    } finally {
      runLock.current = false
      if (alive.current) setBusy(false)
    }
  }, [busy, game, dialog, input, loseHeart, sendResult])

  const totals = useMemo(() => DIFFICULTIES.reduce((acc, key) => {
    const item = progress.items[key]
    if (item?.xp) {
      acc.max += item.xp
      if (item.cleared) acc.earned += item.xp
    }
    return acc
  }, { earned: 0, max: 0 }), [progress])

  return (
    <div className={styles.root} style={MOTION_VARS}>
      <header className={styles.header}>
        <h1>{bank.title}</h1>
        <p>Python 코드 빈칸을 채워 캐릭터를 움직이고 미로를 탈출하세요.</p>
        {SOLO_RECORDS_ENABLED && game && !game.matchId && <p role="status">이번 판은 전적에 저장되지 않아요.</p>}
        {progress.status === 'ready' && totals.max > 0 && (
          <div className={styles.xpBox}>{bank.title} XP <span>{totals.earned}</span> / {totals.max}</div>
        )}
      </header>

      {game ? (
        <PlayScreen
          game={game}
          input={input}
          setInput={setInput}
          output={output}
          hint={hint}
          setHint={setHint}
          busy={busy || Boolean(dialog)}
          bump={bump}
          onRun={run}
          onBack={toSelect}
          inputRef={inputRef}
        />
      ) : (
        <LevelSelect progress={progress} onStart={startLevel} startState={startState} />
      )}

      {dialog && (
        <div className={styles.overlay}>
          <div className={styles.dialog} role="dialog" aria-modal="true" aria-labelledby="maze-dialog-title" ref={dialogRef}>
            <ResultDialog dialog={dialog} hearts={game?.hearts} onRetry={() => startLevel(game.difficulty)}
              onSelect={toSelect} onResend={() => sendResult(game, dialog.solved, dialog.events, dialog.success)} />
          </div>
        </div>
      )}
    </div>
  )
}

function LevelSelect({ progress, onStart, startState }) {
  return (
    <section aria-label="난이도 선택">
      {progress.status === 'error' && (
        <p className={styles.notice} role="status">클리어 기록을 불러오지 못했어요. 게임은 할 수 있어요. ({progress.message})</p>
      )}
      {startState.phase === 'starting' && <p role="status">게임을 준비하고 있어요…</p>}
      {startState.phase === 'error' && (
        <div className={styles.notice} role="alert">
          <p>게임 기록을 준비하지 못했어요. {startState.message}</p>
          <button type="button" onClick={() => onStart(startState.difficulty)}>다시 연결</button>
          <button type="button" onClick={() => onStart(startState.difficulty, true)}>기록 없이 플레이</button>
        </div>
      )}
      <div className={styles.levels}>
        {DIFFICULTIES.map(key => {
          const level = LEVELS[key]
          const item = progress.items[key]
          const reward = { loading: '불러오는 중', error: '보상 정보를 불러오지 못했어요' }[progress.status]
            ?? (item?.xp ? `최초 클리어 +${item.xp} XP` : 'XP 준비 중')
          return (
            <button key={key} type="button" className={styles.levelCard} disabled={startState.phase === 'starting'} onClick={() => onStart(key)}>
              <span className={`${styles.badge} ${item?.cleared ? '' : styles.badgeOff}`}>
                {item?.cleared ? '클리어' : '미클리어'}
              </span>
              <h2>{level.name}<small>{level.tag}</small></h2>
              <MiniMap level={level} />
              <dl>
                <dt>학습</dt><dd>{level.topic}</dd>
                <dt>미로</dt><dd>{level.n}×{level.n} · {level.problems.length}문제 중 {level.segments.length}문제 랜덤</dd>
                <dt>보상</dt><dd>{reward}</dd>
              </dl>
            </button>
          )
        })}
      </div>
    </section>
  )
}

function PlayScreen({ game, input, setInput, output, hint, setHint, busy, bump, onRun, onBack, inputRef }) {
  const level = LEVELS[game.difficulty]
  const problem = game.problems[game.index]
  const [direction, steps] = level.segments[game.index]
  const last = game.index === level.segments.length - 1

  return (
    <section className={styles.play} aria-label={`${level.name} 미로`}>
      <div className={styles.housing}>
        <div className={styles.hud}>
          <h2>{level.name}<small>{level.topic}</small></h2>
          <div className={styles.hearts} role="img" aria-label={`남은 하트 ${game.hearts}개`}>
            {Array.from({ length: bank.hearts }, (_, i) => <Heart key={i} on={i < game.hearts} />)}
          </div>
        </div>
        <Board level={level} pos={game.pos} trail={game.trail} bump={bump}
          target={last ? null : level.targets[game.index]} />
      </div>

      <div className={styles.panel}>
        <div className={styles.questionHead}>
          <h3>문제 {game.index + 1} / {level.segments.length} · {problem.concept}</h3>
          <div className={styles.stepBar} aria-hidden="true">
            {level.segments.map((_, i) => (
              <i key={i} className={i < game.index ? styles.stepDone : i === game.index ? styles.stepNow : ''} />
            ))}
          </div>
        </div>
        <p className={styles.task}>{DIRECTIONS[direction].label} {steps}칸 가도록 빈칸을 채우세요.</p>
        <CodePanel ref={inputRef} problem={problem} direction={direction} value={input}
          onChange={setInput} onSubmit={onRun} disabled={busy} />
        <div className={styles.actions}>
          <button type="button" className={styles.runButton} onClick={onRun} disabled={busy}>실행 ▶</button>
          <button type="button" className={styles.ghostButton} onClick={() => setHint(h => !h)} aria-expanded={hint}>힌트</button>
          <button type="button" className={styles.ghostButton} onClick={onBack} disabled={busy}>난이도 선택</button>
        </div>
        {hint && <p className={styles.hint}>{problem.hint}</p>}
        <div className={styles.output} role="status" aria-live="polite">
          {output.map((line, i) => (
            <span key={i} className={line.tone === 'bad' ? styles.bad : line.tone === 'good' ? styles.good : ''}>
              {line.text}{i < output.length - 1 ? '\n' : ''}
            </span>
          ))}
        </div>
      </div>
    </section>
  )
}

function ResultDialog({ dialog, hearts, onRetry, onSelect, onResend }) {
  const heading = dialog.kind === 'fail' ? '탈출 실패' : '탈출 성공!'
  if (dialog.state === 'sending') {
    return (
      <>
        <h2 id="maze-dialog-title">{heading}</h2>
        <p role="status">결과를 확인하는 중이에요...</p>
      </>
    )
  }
  if (dialog.state === 'error') {
    return (
      <>
        <h2 id="maze-dialog-title">{heading}</h2>
        <p role="alert">결과를 저장하지 못했어요. {dialog.message}</p>
        <button type="button" className={styles.primaryButton} onClick={onResend}>다시 전송</button>
        <button type="button" className={styles.ghostButton} onClick={onSelect}>난이도 선택</button>
      </>
    )
  }
  if (dialog.kind === 'fail') {
    return (
      <>
        <h2 id="maze-dialog-title">탈출 실패</h2>
        <p>하트를 모두 잃었어요.<br />미로를 처음부터 다시 도전해요.</p>
        {dialog.result?.recorded && <p role="status">게임 전적 저장 완료</p>}
        <button type="button" className={styles.primaryButton} onClick={onRetry}>다시 도전</button>
        <button type="button" className={styles.ghostButton} onClick={onSelect}>난이도 선택</button>
      </>
    )
  }
  const levelName = LEVELS[dialog.difficulty].name
  const { status, earned_xp: earned } = dialog.result
  const message = {
    AWARDED: [`${levelName} 최초 클리어 보상이 Python 스킬 XP에 더해졌어요.`],
    ALREADY: ['이미 보상을 받은 난이도예요.', '다시 깨도 XP는 지급되지 않아요.'],
    UNAVAILABLE: ['XP 지급 준비 중이라 이번 클리어에는 XP가 없어요.'],
  }[status]
  return (
    <>
      <h2 id="maze-dialog-title">탈출 성공!</h2>
      <div className={styles.big}>{status === 'AWARDED' ? `+${earned} XP` : '클리어'}</div>
      <p className={styles.resultMessage}>{message?.map(sentence => <span key={sentence}>{sentence}</span>)}</p>
      {dialog.result?.recorded && <p role="status">게임 전적 저장 완료</p>}
      <p className={styles.resultHearts}>남은 하트 <strong>{hearts}개</strong></p>
      <div className={styles.resultActions}>
        <button type="button" className={styles.primaryButton} onClick={onSelect}>난이도 선택으로</button>
        <button type="button" className={styles.ghostButton} onClick={onRetry}>한 번 더 하기</button>
      </div>
    </>
  )
}
