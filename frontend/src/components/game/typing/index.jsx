import { useEffect, useId, useMemo, useRef, useState } from 'react'
import { shuffleTypingProblems, typingLevels } from './problems'
import { getTypingFeedback } from './typingFeedback'
import { rewardMessage } from './typingRewards'
import { useTypingRewards } from './useTypingRewards'
import styles from './typing.module.css'

const INDENT_WIDTH = 4

function formatElapsedTime(milliseconds) {
  const tenths = Math.floor(milliseconds / 100)
  const minutes = String(Math.floor(tenths / 600)).padStart(2, '0')
  const seconds = String(Math.floor(tenths / 10) % 60).padStart(2, '0')
  return `${minutes}:${seconds}.${tenths % 10}`
}

function RoundTimer({ startedAt, duration }) {
  const [now, setNow] = useState(0)

  useEffect(() => {
    if (startedAt === null || duration !== null) return

    const interval = window.setInterval(() => setNow(performance.now()), 100)
    return () => window.clearInterval(interval)
  }, [startedAt, duration])

  const elapsed = duration ?? (startedAt === null ? 0 : Math.max(0, now - startedAt))

  return <span role="timer" aria-label="경과 시간" className={styles.count}>{formatElapsedTime(elapsed)}</span>
}

function displayCharacter(character) {
  if (character === ' ') return '·'
  if (character === '\n') return '↵'
  if (character === '\t') return '⇥'
  return character
}

function CodePreview({ lines, characters, feedback, cursor, targetRef }) {
  const trailingSlots = Math.max(1, characters.length - feedback.total + 1)
  let offset = 0

  return lines.map((line, lineIndex) => {
    const indent = line.length - line.trimStart().length
    const ending = lineIndex < lines.length - 1 ? ['\n'] : Array(trailingSlots).fill('')

    return (
      <div key={lineIndex} className={styles.line}>
        {[...line, ...ending].map((character, column) => {
          const index = offset++
          const entered = characters[index]
          const missing = entered === undefined && feedback.slots[index]?.missing
          const indentSpace = column < indent
          const marker = indentSpace || character === '\n' || character === '\t'
          const current = index === cursor
          // Each visible slot compares its own characters, regardless of the final score alignment.
          const match = entered === character
          const wrong = entered !== undefined && !match
          const shown = entered ?? character
          const glyph = wrong || marker ? displayCharacter(shown) : shown

          return (
            <span
              key={column}
              ref={current ? targetRef : undefined}
              className={[
                styles.character,
                marker && styles.whitespace,
                indentSpace && column % INDENT_WIDTH === 0 && styles.indentGuide,
                match && styles.typed,
                current && styles.current,
                (wrong || missing) && styles.wrong,
                missing && styles.omitted,
              ].filter(Boolean).join(' ')}
            >
              {entered?.codePointAt(0) > 0xff ? <span className={styles.compactGlyph}>{glyph}</span> : glyph}
            </span>
          )
        })}
      </div>
    )
  })
}

export default function TypingGame() {
  const [level, setLevel] = useState(null)
  const [problemOrder, setProblemOrder] = useState([])
  const [problemIndex, setProblemIndex] = useState(0)
  const [input, setInput] = useState('')
  const [cursor, setCursor] = useState(0)
  const [composing, setComposing] = useState(false)
  const [submitted, setSubmitted] = useState(false)
  const [startedAt, setStartedAt] = useState(null)
  const [duration, setDuration] = useState(null)
  const [pasted, setPasted] = useState(false)
  const pastedRef = useRef(false)
  const inputRef = useRef(null)
  const viewportRef = useRef(null)
  const targetRef = useRef(null)
  const resultRef = useRef(null)
  const restartRef = useRef(null)
  const id = useId()
  const problem = problemOrder[problemIndex]
  const code = problem?.code ?? ''
  const lines = code.split('\n')
  const characters = [...input]
  const feedback = useMemo(() => getTypingFeedback(code, input, submitted), [code, input, submitted])
  const complete = submitted && !composing
  const lastProblem = problemIndex === problemOrder.length - 1
  const speed = duration > 0 ? Math.round((feedback.correct * 60_000) / duration) : null
  const rewards = useTypingRewards({ problem, difficulty: level?.key, input, complete, pasted })

  useEffect(() => {
    if (complete) resultRef.current?.focus()
    else if (problem && rewards.ready) inputRef.current?.focus()
  }, [complete, problem, rewards.ready])

  useEffect(() => {
    const viewport = viewportRef.current
    const target = targetRef.current
    if (!viewport || !target) return

    const targetBounds = target.getBoundingClientRect()
    const viewportBounds = viewport.getBoundingClientRect()
    const padding = 16
    if (targetBounds.right > viewportBounds.right - padding) {
      viewport.scrollLeft += targetBounds.right - viewportBounds.right + padding
    } else if (targetBounds.left < viewportBounds.left + padding) {
      viewport.scrollLeft += targetBounds.left - viewportBounds.left - padding
    }
  }, [problem, cursor, feedback])

  function restart() {
    if (rewards.locked) return
    rewards.reset()
    pastedRef.current = false
    setPasted(false)
    setInput('')
    setCursor(0)
    setComposing(false)
    setSubmitted(false)
    setStartedAt(null)
    setDuration(null)
    inputRef.current?.focus()
  }

  function selectDifficulty(nextLevel) {
    if (rewards.locked || nextLevel === level) return
    setLevel(nextLevel)
    setProblemOrder(shuffleTypingProblems(nextLevel.problems))
    setProblemIndex(0)
    restart()
  }

  function nextProblem() {
    if (rewards.locked) return
    if (lastProblem) setProblemOrder(shuffleTypingProblems(level.problems, problem))
    setProblemIndex(lastProblem ? 0 : problemIndex + 1)
    restart()
  }

  function updateInput(element, inComposition = false) {
    if (!rewards.ready || complete) return
    const limit = feedback.total * 2
    const value = [...element.value.slice(0, limit * 2)].slice(0, limit).join('')
    const position = [...value.slice(0, element.selectionEnd)].length
    setInput(value)
    setPasted(pastedRef.current)
    setCursor(position)

    if (inComposition || !value) return

    const now = performance.now()
    if (startedAt === null) setStartedAt(now)
    if (getTypingFeedback(code, value).complete) {
      setSubmitted(true)
      setDuration(now - (startedAt ?? now))
    }
  }

  function finishRound() {
    if (!rewards.ready) return
    setSubmitted(true)
    setDuration(startedAt === null ? 0 : performance.now() - startedAt)
  }

  function handleEditorKeyDown(event) {
    if (!rewards.ready || complete || composing || event.nativeEvent.isComposing) return

    if (event.key === 'Escape') {
      event.preventDefault()
      restartRef.current?.focus()
      return
    }

    if (event.key !== 'Tab' || event.shiftKey || event.ctrlKey || event.altKey || event.metaKey) return

    event.preventDefault()
    const editor = event.currentTarget
    editor.setRangeText(' '.repeat(INDENT_WIDTH), editor.selectionStart, editor.selectionEnd, 'end')
    updateInput(editor)
  }

  function markPasted() {
    if (!rewards.ready || complete) return
    pastedRef.current = true
    setPasted(true)
  }

  return (
    <section className={`pq-card ${styles.game}`} aria-labelledby={`${id}-title`}>
      <header className={styles.header}>
        <h2 id={`${id}-title`}>파이썬 타자 게임</h2>
        <p>코드를 끝까지 입력하고 내 정확도와 타자 기록을 확인해 보세요.</p>
        <p className={styles.rewardGuide}>
          예제별 최초 1회, 정확도 100%로 완료하면 XP를 받아요. 붙여넣기한 판은 연습으로 처리돼요.
        </p>
        <div className={styles.rewardGuide} aria-live="polite">
          {!rewards.progress ? 'XP 보상 정보를 확인하고 있어요…'
            : rewards.progress.error || (!rewards.progress.available ? 'XP 지급을 준비하고 있어요.'
              : `오늘 타자게임 XP ${rewards.progress.today_xp} / ${rewards.progress.daily_limit}`)}
          {rewards.progress?.error && <button type="button" onClick={rewards.refresh}>다시 확인</button>}
        </div>
      </header>

      <fieldset className={styles.difficulties}>
        <legend>난이도 선택</legend>
        <div className={styles.options}>
          {typingLevels.map(option => (
            <button
              key={option.difficulty}
              type="button"
              aria-pressed={level === option}
              className={styles.option}
              disabled={rewards.locked}
              onClick={() => selectDifficulty(option)}
            >
              <strong>{option.difficulty}</strong>
              <span>{option.description}</span>
              {rewards.progress?.available && <span>예제별 최초 완료 +{rewards.progress.rewards[option.key]} XP</span>}
            </button>
          ))}
        </div>
      </fieldset>

      {problem && (
        <div className={styles.round}>
          {!rewards.ready && (
            <div className={styles.rewardGuide}>
              <button type="button" className="pq-primary" onClick={rewards.start}
                disabled={rewards.session.phase === 'starting'}>
                {rewards.session.phase === 'starting' ? '게임 준비 중…' : '기록 게임 시작'}
              </button>
              <p>기록용 시간은 게임 시작부터 서버에서 측정해요.</p>
              {rewards.session.phase === 'error' && <>
                <p role="alert">전적 저장을 준비하지 못했어요. {rewards.session.message}</p>
                <button type="button" onClick={rewards.playUntracked}>기록 없이 플레이</button>
              </>}
            </div>
          )}
          {rewards.session.untracked && <p role="status">이번 판은 전적에 저장되지 않아요.</p>}
          <div className={styles.editor}>
            <div className={styles.editorHeader}>
              <h3 id={`${id}-problem`}>{problem.title}</h3>
              <div className={styles.progress}>
                <span className={styles.problemNumber}>예제 {problemIndex + 1} / {problemOrder.length}</span>
                {rewards.progress?.cleared_problem_ids?.includes(problem.id) && <span>최초 보상 완료</span>}
                <RoundTimer startedAt={startedAt} duration={duration} />
                <span className={styles.count}>{Math.min(characters.length, feedback.total)} / {feedback.total}자</span>
              </div>
            </div>
            <div ref={viewportRef} className={styles.viewport}>
              <div className={styles.canvas}>
                <div className={styles.lineNumbers} aria-hidden="true">
                  {lines.map((_, index) => <div key={index}>{index + 1}</div>)}
                </div>
                <div className={styles.codePane}>
                  <div aria-hidden="true" className={styles.preview}>
                    <CodePreview
                      lines={lines}
                      characters={characters}
                      feedback={feedback}
                      cursor={complete ? -1 : cursor}
                      targetRef={targetRef}
                    />
                  </div>
                  <pre className={styles.screenReaderOnly} aria-label="예제 코드">{code}</pre>
                  <textarea
                    ref={inputRef}
                    aria-label="코드 입력"
                    aria-describedby={`${id}-problem ${id}-keys`}
                    className={styles.input}
                    wrap="off"
                    value={input}
                    onKeyDown={handleEditorKeyDown}
                    onPaste={markPasted}
                    onDrop={markPasted}
                    onBeforeInput={event => {
                      if (['insertFromPaste', 'insertFromDrop', 'insertFromPasteAsQuotation'].includes(event.nativeEvent.inputType)) markPasted()
                    }}
                    onChange={event => updateInput(event.currentTarget, composing || event.nativeEvent.isComposing)}
                    onSelect={event => {
                      const { value, selectionEnd } = event.currentTarget
                      setCursor([...value.slice(0, selectionEnd)].length)
                    }}
                    onCompositionStart={() => setComposing(true)}
                    onCompositionEnd={event => {
                      setComposing(false)
                      updateInput(event.currentTarget)
                    }}
                    readOnly={complete || !rewards.ready}
                    spellCheck={false}
                    autoCapitalize="off"
                    autoCorrect="off"
                    autoComplete="off"
                  />
                </div>
              </div>
            </div>
            <p id={`${id}-keys`} className={styles.keys}>
              <span><kbd>Tab</kbd> 또는 <kbd>Space</kbd> {INDENT_WIDTH}번으로 들여쓰기</span>
              <span><kbd>Enter</kbd>로 줄바꿈</span>
              <span><kbd>Esc</kbd>로 입력칸 나가기</span>
              {pasted && <span role="status">붙여넣기 감지: 이번 판은 XP 없이 연습해요.</span>}
            </p>
          </div>

          {complete ? (
            <section className={styles.result} aria-labelledby={`${id}-result`}>
              <div className={styles.resultSummary}>
                <h3 id={`${id}-result`} ref={resultRef} tabIndex={-1}>예제 완료</h3>
                <p className={styles.rewardStatus} role="status">{rewardMessage(rewards.reward)}</p>
                {rewards.reward?.recorded && <p role="status">{rewards.reward.practice ? '연습 기록' : '게임 전적'} 저장 완료 · 서버 기록 {formatElapsedTime(rewards.reward.duration_ms ?? 0)}</p>}
                {!rewards.reward?.recorded && ['ERROR', 'UNAVAILABLE', 'AUTH_REQUIRED'].includes(rewards.reward?.status) && (
                  <button type="button" onClick={rewards.retry}>{rewards.session.phase === 'active' ? '게임 결과 다시 전송' : 'XP 지급 다시 확인'}</button>
                )}
                <dl className={styles.scores}>
                  <div><dt>정확도</dt><dd>{feedback.accuracy}%</dd></div>
                  <div><dt>완료 시간</dt><dd>{formatElapsedTime(duration ?? 0)}</dd></div>
                  <div><dt>분당 타수</dt><dd>{speed === null ? '—' : `${speed}타`}</dd></div>
                  <div><dt>맞힌 글자</dt><dd>{feedback.correct} / {feedback.total}자</dd></div>
                  <div><dt>오타</dt><dd>{feedback.mistakes}자</dd></div>
                  <div><dt>빠뜨린 글자</dt><dd>{feedback.missing}자</dd></div>
                </dl>
              </div>
              <div className={styles.actions}>
                <button type="button" disabled={rewards.locked} onClick={restart}>같은 예제 다시 하기</button>
                <button type="button" className="pq-primary" disabled={rewards.locked} onClick={nextProblem}>
                  {lastProblem ? '새 순서로 시작' : '다음 예제'}
                </button>
              </div>
            </section>
          ) : (
            <div className={styles.actions}>
              <button ref={restartRef} type="button" disabled={rewards.locked} onClick={restart}>다시 시작</button>
              <button type="button" className="pq-primary" disabled={!rewards.ready || !input || composing} onClick={finishRound}>
                결과 보기
              </button>
            </div>
          )}
        </div>
      )}
    </section>
  )
}
