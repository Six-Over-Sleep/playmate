import { useEffect, useId, useRef, useState } from 'react'
import { typingLevels } from './problems'
import { getTypingFeedback } from './typingFeedback'
import styles from './typing.module.css'

function displayCharacter(character) {
  if (character === ' ') return '·'
  if (character === '\n') return '↵'
  if (character === '\t') return '⇥'
  return character
}

function CodePreview({ lines, typed, cursor, targetRef }) {
  let offset = 0

  return lines.map((line, lineIndex) => {
    const indent = line.length - line.trimStart().length
    const ending = lineIndex < lines.length - 1 ? '\n' : ''

    return (
      <div key={lineIndex} className={styles.line}>
        {[...line, ending].map((character, column) => {
          const index = offset++
          const entered = typed[index]
          const indentSpace = column < indent
          const marker = indentSpace || character === '\n'
          const current = index === cursor
          const wrong = entered !== undefined && entered !== character
          const shown = entered ?? character

          return (
            <span
              key={column}
              ref={current ? targetRef : undefined}
              className={[
                styles.character,
                marker && styles.whitespace,
                indentSpace && column % 4 === 0 && styles.indentGuide,
                entered !== undefined && styles.typed,
                current && styles.current,
                wrong && styles.wrong,
              ].filter(Boolean).join(' ')}
            >
              {wrong || marker ? displayCharacter(shown) : shown}
            </span>
          )
        })}
      </div>
    )
  })
}

export default function TypingGame() {
  const [level, setLevel] = useState(null)
  const [problemIndex, setProblemIndex] = useState(0)
  const [input, setInput] = useState('')
  const [cursor, setCursor] = useState(0)
  const [composing, setComposing] = useState(false)
  const inputRef = useRef(null)
  const viewportRef = useRef(null)
  const targetRef = useRef(null)
  const resultRef = useRef(null)
  const id = useId()
  const problem = level?.problems[problemIndex]
  const code = problem?.code ?? ''
  const lines = code.split('\n')
  const feedback = getTypingFeedback(code, input)
  const complete = feedback.complete && !composing
  const lastProblem = problemIndex === level?.problems.length - 1

  useEffect(() => {
    if (complete) resultRef.current?.focus()
    else if (problem) inputRef.current?.focus()
  }, [complete, problem])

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
  }, [problem, cursor])

  function restart() {
    setInput('')
    setCursor(0)
    setComposing(false)
    inputRef.current?.focus()
  }

  function selectDifficulty(nextLevel) {
    if (nextLevel === level) return
    setLevel(nextLevel)
    setProblemIndex(0)
    restart()
  }

  function nextProblem() {
    setProblemIndex(lastProblem ? 0 : problemIndex + 1)
    restart()
  }

  function updateInput(element, inComposition = false) {
    const value = inComposition ? element.value : [...element.value].slice(0, feedback.total).join('')
    const position = [...value.slice(0, element.selectionEnd)].length
    setInput(value)
    setCursor(position)
  }

  return (
    <section className={`pq-card ${styles.game}`} aria-labelledby={`${id}-title`}>
      <header className={styles.header}>
        <h2 id={`${id}-title`}>파이썬 타자 게임</h2>
        <p>코드를 끝까지 입력하고 내 정확도를 확인해 보세요.</p>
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
              onClick={() => selectDifficulty(option)}
            >
              <strong>{option.difficulty}</strong>
              <span>{option.description}</span>
            </button>
          ))}
        </div>
      </fieldset>

      {problem && (
        <div className={styles.round}>
          <div className={styles.editor}>
            <div className={styles.editorHeader}>
              <h3 id={`${id}-problem`}>{problem.title}</h3>
              <div className={styles.progress}>
                <span className={styles.problemNumber}>예제 {problemIndex + 1} / {level.problems.length}</span>
                <span className={styles.count}>{feedback.typed.length} / {feedback.total}자</span>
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
                      typed={feedback.typed}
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
                    onChange={event => updateInput(event.currentTarget, event.nativeEvent.isComposing)}
                    onSelect={event => {
                      const { value, selectionEnd } = event.currentTarget
                      setCursor([...value.slice(0, selectionEnd)].length)
                    }}
                    onCompositionStart={() => setComposing(true)}
                    onCompositionEnd={event => {
                      setComposing(false)
                      updateInput(event.currentTarget)
                    }}
                    readOnly={complete}
                    spellCheck={false}
                    autoCapitalize="off"
                    autoCorrect="off"
                    autoComplete="off"
                  />
                </div>
              </div>
            </div>
            <p id={`${id}-keys`} className={styles.keys}>
              <span><kbd>Space</kbd> 4번으로 들여쓰기</span>
              <span><kbd>Enter</kbd>로 줄바꿈</span>
            </p>
          </div>

          {complete ? (
            <section className={styles.result} aria-labelledby={`${id}-result`}>
              <div>
                <h3 id={`${id}-result`} ref={resultRef} tabIndex={-1}>예제 완료</h3>
                <dl className={styles.scores}>
                  <div><dt>정확도</dt><dd>{feedback.accuracy}%</dd></div>
                  <div><dt>맞힌 글자</dt><dd>{feedback.correct} / {feedback.total}자</dd></div>
                  <div><dt>오타</dt><dd>{feedback.mistakes}자</dd></div>
                </dl>
              </div>
              <div className={styles.actions}>
                <button type="button" onClick={restart}>같은 예제 다시 하기</button>
                <button type="button" className="pq-primary" onClick={nextProblem}>
                  {lastProblem ? '첫 예제로 돌아가기' : '다음 예제'}
                </button>
              </div>
            </section>
          ) : (
            <div className={styles.actions}>
              <button type="button" onClick={restart}>다시 시작</button>
            </div>
          )}
        </div>
      )}
    </section>
  )
}
