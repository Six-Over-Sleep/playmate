import { useEffect, useId, useRef, useState } from 'react'
import { typingProblems } from './problems'
import { getTypingFeedback } from './typingFeedback'
import styles from './typing.module.css'

export default function TypingGame() {
  const [problem, setProblem] = useState(null)
  const [input, setInput] = useState('')
  const inputRef = useRef(null)
  const id = useId()

  useEffect(() => {
    if (problem) inputRef.current?.focus()
  }, [problem])

  function selectDifficulty(nextProblem) {
    if (nextProblem === problem) return
    setInput('')
    setProblem(nextProblem)
  }

  function restart() {
    setInput('')
    inputRef.current?.focus()
  }

  const code = problem?.code ?? ''
  const { matched, mistake, complete } = getTypingFeedback(code, input)
  const wrongCharacter = mistake ? code[matched] : undefined

  return (
    <section className={`pq-card ${styles.game}`} aria-labelledby={`${id}-title`}>
      <header className={styles.header}>
        <h2 id={`${id}-title`}>파이썬 타자 게임</h2>
        <p>예제 코드를 줄바꿈과 들여쓰기까지 그대로 입력하세요.</p>
      </header>

      <fieldset className={styles.difficulties}>
        <legend>난이도 선택</legend>
        <div className={styles.options}>
          {typingProblems.map(option => (
            <button
              key={option.difficulty}
              type="button"
              aria-pressed={problem === option}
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
          <h3>{problem.title}</h3>
          <div className={styles.editors}>
            <div className={styles.editor}>
              <h4>예제 코드</h4>
              <pre className={styles.code}><code>
                <span className={styles.matched}>{code.slice(0, matched)}</span>
                {wrongCharacter !== undefined && (
                  <mark className={styles.wrong}>
                    {wrongCharacter === '\n' && <span aria-hidden="true">↵</span>}
                    {wrongCharacter}
                  </mark>
                )}
                {code.slice(wrongCharacter === undefined ? matched : matched + 1)}
              </code></pre>
            </div>
            <div className={styles.editor}>
              <label htmlFor={`${id}-input`}>코드 입력</label>
              <textarea
                ref={inputRef}
                id={`${id}-input`}
                className={styles.input}
                wrap="off"
                rows={Math.max(3, code.split('\n').length)}
                value={input}
                onChange={event => setInput(event.target.value)}
                readOnly={complete}
                aria-invalid={Boolean(mistake)}
                aria-describedby={`${id}-feedback`}
                spellCheck={false}
                autoCapitalize="off"
                autoCorrect="off"
                autoComplete="off"
              />
            </div>
          </div>

          <div className={styles.footer}>
            <p id={`${id}-feedback`} role="status" className={styles.feedback}>
              {complete && <strong className={styles.matched}>완료! 예제와 정확히 일치해요.</strong>}
              {mistake && (
                <span className={styles.errorText}>
                  {wrongCharacter === undefined
                    ? '예제보다 더 입력했어요.'
                    : `${mistake.line}번째 줄, ${mistake.column}번째 칸에 오타가 있어요.`}
                </span>
              )}
            </p>
            <button type="button" className="pq-primary" onClick={restart}>
              다시 시작
            </button>
          </div>
        </div>
      )}
    </section>
  )
}
