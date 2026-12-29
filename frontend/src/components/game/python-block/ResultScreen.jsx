import { indentedCode } from './blockOrder'
import { codeShuffleApi } from './codeShuffleApi'
import { useRequest, useStart } from './hooks'
import { STATUS, formatDuration, formatScore, modeLabel, runDuration, xpMessage } from './labels'
import { Code, ErrorBox, Loading, PythonCode } from './ui'
import styles from './codeShuffle.module.css'

/** 정답·해설은 경기가 끝난 뒤 이 화면이 열릴 때 결과 API로만 받는다. */
export default function ResultScreen({ go, onSession, runId }) {
  const result = useRequest((signal) => codeShuffleApi.result(runId, signal), runId, onSession)
  const { starting, message, start } = useStart({ go, onSession })

  if (result.loading && !result.data) return <Loading>결과를 불러오는 중...</Loading>
  if (result.error) {
    const running = result.error.code === 'RUN_IN_PROGRESS'
    return (
      <section className="pq-card">
        <h2>{running ? '아직 진행 중인 경기예요' : '결과를 불러오지 못했어요'}</h2>
        {running
          ? <p>경기가 끝나면 정답과 해설을 볼 수 있어요.</p>
          : <ErrorBox message={result.error.message} onRetry={result.reload} />}
        <div className={styles.actions}>
          {running && <button type="button" className="pq-primary" onClick={() => go('play', { runId })}>이어하기</button>}
          <button type="button" onClick={() => go('start')}>게임 메인</button>
        </div>
      </section>
    )
  }
  return (
    <ResultView
      result={result.data}
      starting={starting}
      message={message}
      go={go}
      onRetry={() => start(result.data.run.difficulty, result.data.run.run_id)}
      onNext={() => start(result.data.run.difficulty)}
    />
  )
}

export function ResultView({ result, starting, message, go, onRetry, onNext }) {
  const { run, attempts, reveal } = result
  const status = STATUS[run.run_status]
  const blocks = new Map(run.problem.blocks.map((block) => [block.id, block]))
  const cleared = run.run_status === 'CLEARED'
  const primary = cleared ? 'next' : run.run_status === 'ABANDONED' ? 'home' : 'retry'
  const actions = {
    next: <button key="next" type="button" className={primary === 'next' ? 'pq-primary' : undefined} disabled={starting} onClick={onNext}>
      {starting ? '시작하는 중...' : '다음 문제'}
    </button>,
    retry: <button key="retry" type="button" className={primary === 'retry' ? 'pq-primary' : undefined} disabled={starting} onClick={onRetry}>같은 문제 다시 도전 (연습)</button>,
    records: <button key="records" type="button" onClick={() => go('records')}>내 기록 확인</button>,
    home: <button key="home" type="button" className={primary === 'home' ? 'pq-primary' : undefined} onClick={() => go('start')}>게임 메인</button>,
  }
  const score = <div className={styles.finalScore}><dt>최종 점수</dt><dd>{formatScore(run.score)}</dd></div>
  const xp = <div data-awarded={run.xp_awarded > 0 || undefined}><dt>받은 XP</dt><dd>{run.xp_awarded} XP</dd></div>

  return (
    <>
      <section className={styles.outcome} data-status={run.run_status} aria-labelledby="code-shuffle-result">
        <span className={styles.badges}>
          <span className={styles.badgeStatus}>{status.label}</span>
          <span className={styles.badge}>{run.difficulty}</span>
          <span className={run.is_ranked ? styles.badgeRanked : styles.badge}>{modeLabel(run.is_ranked)}</span>
        </span>
        <h1 id="code-shuffle-result">{status.title}</h1>
        <p>{status.text}</p>
        <dl className={styles.resultStats}>
          {cleared && score}
          {cleared && xp}
          <div><dt>사용한 제출</dt><dd>{run.attempts_used} / {run.max_attempts}번</dd></div>
          <div><dt>소요 시간</dt><dd>{formatDuration(runDuration(run))}</dd></div>
          {!cleared && score}
          {!cleared && xp}
        </dl>
        <p className={styles.muted}>{xpMessage(run)}</p>
      </section>

      <div className={styles.resultActions}>
        {actions[primary]}
        {Object.entries(actions).filter(([key]) => key !== primary).map(([, button]) => button)}
      </div>
      <p className={styles.muted}>연습에서는 문제별 힌트를 단계별로 볼 수 있어요.</p>
      {message && <p className={styles.errorText} role="alert">{message}</p>}

      <section className={`pq-card ${styles.solution}`} aria-label="정답과 해설">
        <h2>{run.problem.title}</h2>
        <p>{run.problem.description}</p>
        <h3>정답 코드 <small>Python</small></h3>
        <Code label="정답 코드" python>{reveal.solution}</Code>
        <h3>예상 출력</h3>
        <Code label="예상 출력">{reveal.expected_output}</Code>
        <h3>해설</h3>
        <p className={styles.text}>{reveal.explanation}</p>
      </section>

      <section className={`pq-card ${styles.review}`} aria-label="제출 기록">
        <h2>제출 기록</h2>
        {reveal.accepted_answer_count > 1 && (
          <p className={styles.muted}>정답으로 인정되는 순서는 모두 {reveal.accepted_answer_count}가지예요. 그중 하나를 보여드려요.</p>
        )}
        <div className={styles.comparison}>
          <div className={styles.submissions}>
            {attempts.length === 0 && <p className={styles.muted}>제출한 기록이 없어요.</p>}
            {attempts.map((attempt) => (
              <details key={attempt.attempt_no} name="shuffle-attempt" className={styles.details}>
                <summary>
                  {attempt.attempt_no}번째 제출 <strong data-correct={attempt.correct}>{attempt.correct ? '정답' : '오답'}</strong>
                </summary>
                <Blocks order={attempt.order} blocks={blocks} />
              </details>
            ))}
          </div>
          <details className={styles.details}>
            <summary>정답 블록 순서 · 예시</summary>
            <Blocks order={reveal.answer_order} blocks={blocks} />
          </details>
        </div>
      </section>
    </>
  )
}

function Blocks({ order, blocks }) {
  return (
    <ol className={styles.answer}>
      {order.map((id, index) => (
        <li key={id}>
          <pre aria-label={`${index + 1}번째 블록`}>
            <PythonCode code={blocks.has(id) ? indentedCode(blocks.get(id)) : ''} />
          </pre>
        </li>
      ))}
    </ol>
  )
}
