import { useState } from 'react'

import { codeShuffleApi } from './codeShuffleApi'
import { reasonMessage } from './errors'
import { useRequest, useStart } from './hooks'
import { DIFFICULTY_HINTS, formatLimit, modeLabel } from './labels'
import { ErrorBox, Heading, Loading, PythonCode } from './ui'
import styles from './codeShuffle.module.css'

const loadSummary = (signal) => codeShuffleApi.records({ limit: 1 }, signal)
const loadRankings = (signal) => codeShuffleApi.rankings('ALL', signal)

function tutorialStatus(current, starting) {
  if (starting) return '경기를 시작하고 있어요.'
  if (current.loading) return '진행 중인 경기 확인 중…'
  if (current.error || current.data?.run === undefined) return '경기 조회를 다시 시도해주세요.'
  if (current.data.run) return '진행 중인 경기를 마친 후 이용할 수 있어요.'
  return null
}

/** 화면을 열 때는 조회만 한다. 경기는 시작 버튼을 눌렀을 때만 만들어진다. */
export default function StartScreen({ go, onSession, notice }) {
  const config = useRequest(codeShuffleApi.config, 'config', onSession)
  const current = useRequest(codeShuffleApi.current, 'current', onSession)
  const records = useRequest(loadSummary, 'records', onSession)
  const rankings = useRequest(loadRankings, 'rankings', onSession)
  const [difficulty, setDifficulty] = useState('EASY')
  const { starting, message, start } = useStart({ go, onSession, onInProgress: current.reload })

  return (
    <StartView
      {...{ config, current, records, rankings, difficulty, starting, message, notice, go }}
      onSelect={setDifficulty}
      onStart={() => start(difficulty)}
    />
  )
}

export function StartView({
  config, current, records, rankings, difficulty, starting, message, notice, go, onSelect, onStart,
}) {
  const running = current.data?.run ?? null
  const tutorialBlock = tutorialStatus(current, starting)
  const expiredRunId = current.data?.expired_run_id ?? null
  const progress = records.data?.progress?.available ? records.data.progress.difficulties : []
  const progressOf = (level) => progress.find((item) => item.difficulty === level)
  const canStart = Boolean(config.data?.can_start) && !running && !starting && !current.loading

  return (
    <>
      <div className={styles.intro}>
        <Heading title="Code Shuffle">뒤섞인 Python 코드 블록을 올바른 순서로 배열해보세요.</Heading>
        <figure className={styles.example}>
          <figcaption>배열 예시 · 값을 먼저 정하고 출력해요</figcaption>
          <pre><PythonCode code="print(puzzle_tag)" /></pre>
          <pre><PythonCode code={'puzzle_tag = "GO"'} /></pre>
          <span aria-hidden="true">↑</span>
        </figure>
      </div>

      {notice === 'NO_RUN' && !running && (
        <p className={styles.notice} role="status">진행 중인 경기가 없어요. 난이도를 골라 시작해주세요.</p>
      )}
      {running && (
        <section className={styles.notice} aria-label="진행 중인 경기">
          <div>
            <strong>진행 중인 경기가 있어요</strong>
            <p>{running.difficulty} · {modeLabel(running.is_ranked)} · 제한 시간은 계속 흐르고 있어요.</p>
          </div>
          <button type="button" className="pq-primary" onClick={() => go('play', { runId: running.run_id })}>이어하기</button>
        </section>
      )}
      {expiredRunId && (
        <section className={styles.notice} role="status">
          <span>지난 경기가 시간 초과로 끝났어요.</span>
          <button type="button" onClick={() => go('result', { runId: expiredRunId })}>결과 보기</button>
        </section>
      )}

      <section className="pq-card" aria-label="게임 시작">
        {config.loading && !config.data && <Loading />}
        {config.error && <ErrorBox message={config.error.message} onRetry={config.reload} />}
        {config.data && !config.data.can_start && (
          <ErrorBox message={reasonMessage(config.data.reason)} onRetry={config.reload} retryLabel="다시 확인" />
        )}
        {config.data?.difficulties.length > 0 && (
          <>
            <fieldset className={styles.levels}>
              <legend>난이도 선택</legend>
              <div>
                {config.data.difficulties.map((item) => (
                  <Level
                    key={item.difficulty}
                    item={item}
                    progress={progressOf(item.difficulty)}
                    selected={difficulty === item.difficulty}
                    disabled={starting}
                    onSelect={onSelect}
                  />
                ))}
              </div>
            </fieldset>

            <div className={styles.startRow}>
              <button type="button" className="pq-primary" disabled={!canStart} onClick={onStart}>
                {starting ? '시작하는 중...' : `${difficulty} 시작하기`}
              </button>
              {running && <span className={styles.muted}>진행 중인 경기를 끝낸 뒤 새로 시작할 수 있어요.</span>}
              {!running && progressOf(difficulty)?.remaining_count === 0 && (
                <span className={styles.muted}>공식 도전을 모두 마쳐서 연습으로 시작돼요.</span>
              )}
            </div>
          </>
        )}
        {current.error && <ErrorBox message="진행 중인 경기를 확인하지 못했어요." onRetry={current.reload} />}
        {message && <p className={styles.errorText} role="alert">{message}</p>}
        <div className={styles.tutorialEntry}>
          <div>
            <strong>처음이라면 · 3단계 실습</strong>
            <p className={styles.muted}>{tutorialBlock ?? '시간 제한과 기록 없이 블록 이동부터 배워요.'}</p>
          </div>
          <button type="button" disabled={Boolean(tutorialBlock)} onClick={() => go('tutorial')}>튜토리얼 시작</button>
        </div>
      </section>

      <div className={styles.columns}>
        <Rules config={config.data} />
        <section className={`pq-card ${styles.summaryCard}`} aria-label="내 기록과 랭킹">
          <h2>내 기록과 랭킹 <small>전체 난이도 · 공식</small></h2>
          <MySummary records={records} rankings={rankings} />
          <div className={styles.summaryActions}>
            <button type="button" onClick={() => go('records')}>내 기록</button>
            <button type="button" onClick={() => go('rankings')}>랭킹</button>
          </div>
        </section>
      </div>
    </>
  )
}

function Level({ item, progress, selected, disabled, onSelect }) {
  return (
    <button
      type="button"
      className={styles.level}
      data-level={item.difficulty}
      aria-pressed={selected}
      disabled={disabled}
      onClick={() => onSelect(item.difficulty)}
    >
      <strong>{item.difficulty}{selected && <span aria-hidden="true">✓ 선택</span>}</strong>
      <span>{DIFFICULTY_HINTS[item.difficulty]}</span>
      <span className={styles.facts}>
        <span>{formatLimit(item.time_limit_ms)}</span>
        <span>{item.problem_count}문제</span>
        <span>{item.xp_amount == null ? 'XP 준비 중' : `${item.xp_amount} XP`}</span>
      </span>
      {progress && (
        <>
          <span className={styles.usage}>공식 도전 {progress.attempted_count} / {progress.active_count}</span>
          <progress
            max={Math.max(1, progress.active_count)}
            value={progress.attempted_count}
            aria-label={`${item.difficulty} 공식 도전 진행률`}
          />
          <span>성공 {progress.cleared_count} · 공식 도전 {progress.remaining_count}문제 남음</span>
        </>
      )}
    </button>
  )
}

function Rules({ config }) {
  const limit = config?.daily_xp_limit
  const xpNote = config && !config.xp_available
    ? '지금은 XP를 지급할 수 없지만 게임과 기록은 이용할 수 있어요.'
    : `${limit ? `하루 ${limit} XP 한도` : '일일 한도'} 등에 따라 실제 지급량은 달라질 수 있어요.`
  return (
    <section className="pq-card" aria-label="게임 규칙">
      <h2>게임 규칙</h2>
      <ul className={styles.rules}>
        <li>제한 시간 안에 순서를 완성하면 성공이에요. 제출은 최대 {config?.max_attempts ?? 3}번까지 할 수 있어요.</li>
        <li>공식 도전은 문제마다 처음 한 번뿐이에요. 다시 도전하면 연습 기록으로 남아요.</li>
        <li>빨리 맞히고 오답이 적을수록 점수가 높아요.</li>
        <li>공식 도전에 성공하면 XP를 받아요. {xpNote}</li>
      </ul>
    </section>
  )
}

function MySummary({ records, rankings }) {
  const ranked = records.data?.summary?.ranked
  const me = rankings.data?.me
  const unavailable = (request) => request.loading ? '조회 중' : request.error ? '조회 실패' : '자료 없음'
  const value = (number, unit) => number == null ? unavailable(records) : `${number.toLocaleString('ko-KR')}${unit}`
  return (
    <div className={styles.summaryBody} aria-live="polite">
      <dl className={styles.summaryStats}>
        <div><dt>내 순위</dt><dd>{me ? `${me.rank.toLocaleString('ko-KR')}위` : rankings.data ? '미참여' : unavailable(rankings)}</dd></div>
        <div><dt>누적 공식 점수</dt><dd>{value(ranked?.total_score, '점')}</dd></div>
        <div><dt>공식 성공</dt><dd>{value(ranked?.cleared_count, '번')}</dd></div>
      </dl>
      {records.error && rankings.error && <p className={styles.muted}>지금은 기록을 불러올 수 없어요.</p>}
      {records.error && <button type="button" onClick={records.reload}>기록 다시 시도</button>}
      {rankings.error && <button type="button" onClick={rankings.reload}>랭킹 다시 시도</button>}
    </div>
  )
}
