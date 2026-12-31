import { useEffect, useReducer, useRef } from 'react'

import BlockList from './BlockList'
import { indentedCode, moveBlock } from './blockOrder'
import { lessons } from './tutorialData'
import { tutorialReducer, tutorialState } from './tutorialOrder'
import { Code } from './ui'
import styles from './codeShuffle.module.css'

export default function TutorialScreen({ active, onExit }) {
  const [{ step, order, feedback, solved, completed }, dispatch] = useReducer(tutorialReducer, undefined, tutorialState)
  const heading = useRef(null)
  const lesson = lessons[step]
  const total = lessons.length
  const last = step === total - 1

  useEffect(() => {
    if (active) heading.current?.focus()
  }, [active, step])

  if (!active) return null

  function move(from, to) {
    const next = moveBlock(order, from, to)
    if (next === order || solved) return false
    dispatch({ type: 'move', order: next })
    return true
  }

  if (!lesson) {
    return (
      <section className={`pq-card ${styles.lesson}`}>
        <h1 ref={heading} tabIndex={-1}>{completed === total ? '튜토리얼 완료!' : '실습 요약'}</h1>
        <strong>{completed}/{total}단계 해결</strong>
        <p>{completed === total ? '변수, 조건문, 반복문을 모두 조립했어요.' : '건너뛴 단계는 해결한 수에 포함하지 않았어요.'}</p>
        <div className={styles.actions}>
          <button type="button" className="pq-primary" onClick={onExit}>게임 메인</button>
          <button type="button" onClick={() => dispatch({ type: 'restart' })}>처음부터 다시 실습</button>
        </div>
      </section>
    )
  }

  return (
    <section className={`pq-card ${styles.lesson}`} aria-labelledby="tutorial-title">
      <div className={styles.heading}>
        <strong>튜토리얼 · {step + 1}/{total}</strong>
        <button type="button" onClick={onExit}>종료</button>
      </div>
      <h1 ref={heading} id="tutorial-title" tabIndex={-1}>{lesson.title}</h1>
      <p>{lesson.concept}</p>
      <strong>{lesson.task}</strong>
      {solved ? (
        <>
          <h2>완성된 코드</h2>
          <Code label="완성된 코드" python>{lesson.blocks.map(indentedCode).join('\n')}</Code>
          <h2>예상 출력</h2>
          <Code label="예상 출력">{lesson.output}</Code>
        </>
      ) : (
        <BlockList key={step} blocks={lesson.blocks} order={order} disabled={false} onMove={move} />
      )}
      <div role="status" aria-live="polite" aria-atomic="true">
        {solved && <p className={styles.lessonSuccess}>✓ 성공! {lesson.summary}</p>}
        {feedback && <p className={styles.lessonRetry}>{feedback}</p>}
      </div>
      <div className={styles.actions}>
        <button type="button" className="pq-primary" onClick={() => dispatch({ type: solved ? 'next' : 'check' })}>
          {solved ? (last ? '실습 결과 보기' : '다음 단계') : '순서 확인'}
        </button>
        {!solved && <button type="button" onClick={() => dispatch({ type: 'skip' })}>건너뛰기</button>}
      </div>
    </section>
  )
}
