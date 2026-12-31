import { useEffect } from 'react'

import { codeShuffleApi } from './codeShuffleApi'
import { useRequest } from './hooks'
import {
  DIFFICULTY_LABELS, MODE_LABELS, STATUS, formatDate, formatDuration, formatRate, formatScore, modeLabel,
} from './labels'
import { ErrorBox, Filter, Heading, Loading } from './ui'
import { DIFFICULTY_FILTERS, MODE_FILTERS, PAGE_SIZE } from './views'
import styles from './codeShuffle.module.css'

const count = (value) => value.toLocaleString('ko-KR')
const STAT_ROWS = [
  ['종료한 경기', (stats) => count(stats.finished_count)],
  ['성공', (stats) => count(stats.cleared_count)],
  ['실패', (stats) => count(stats.failed_count)],
  ['시간 초과', (stats) => count(stats.expired_count)],
  ['포기', (stats) => count(stats.abandoned_count)],
  ['클리어율', (stats) => (stats.finished_count ? formatRate(stats.clear_rate) : '—')],
  ['최고 점수', (stats) => formatScore(stats.best_score)],
  ['최단 클리어', (stats) => formatDuration(stats.fastest_clear_ms)],
  ['정답 제출률', (stats) => (stats.submission_count ? formatRate(stats.submission_accuracy) : '—')],
  ['획득 XP', (stats) => `${count(stats.xp_awarded)} XP`],
]

export default function RecordsScreen({ go, onSession, filters }) {
  const { difficulty, mode, page } = filters
  const records = useRequest(
    (signal) => codeShuffleApi.records({ difficulty, mode, limit: PAGE_SIZE, offset: (page - 1) * PAGE_SIZE }, signal),
    `${difficulty}:${mode}:${page}`,
    onSession,
  )
  const total = records.data?.runs.total
  const pages = Math.max(1, Math.ceil((total ?? 0) / PAGE_SIZE))
  const change = (patch) => go('records', { difficulty, mode, page: 1, ...patch }, { replace: true })

  // 주소로 없는 페이지에 들어오면 마지막 페이지로 옮긴다
  const beyond = !records.loading && total !== undefined && page > pages
  useEffect(() => {
    if (beyond) go('records', { difficulty, mode, page: pages }, { replace: true })
  }, [beyond, go, difficulty, mode, pages])

  return <RecordsView {...{ records, filters, pages, go }} onChange={change} />
}

export function RecordsView({ records, filters, pages, go, onChange }) {
  const { difficulty, mode, page } = filters
  const { data, error, loading, reload } = records

  return (
    <>
      <Heading title="내 기록" onBack={() => go('start')}>난이도를 고르면 통계와 최근 경기가 함께 바뀌어요.</Heading>
      <Filter
        label="난이도"
        options={DIFFICULTY_FILTERS}
        labels={DIFFICULTY_LABELS}
        value={difficulty}
        onChange={(value) => onChange({ difficulty: value })}
      />
      {error && <ErrorBox message={error.message} onRetry={reload} />}
      {loading && <Loading>기록을 불러오는 중...</Loading>}
      {data && (
        <>
          <Summary summary={data.summary} />
          <section className={`pq-card ${styles.history}`} aria-label="최근 경기" aria-busy={loading}>
            <div className="pq-between">
              <h2>최근 경기</h2>
              <Filter
                label="최근 경기 구분"
                options={MODE_FILTERS}
                labels={MODE_LABELS}
                value={mode}
                onChange={(value) => onChange({ mode: value })}
              />
            </div>
            <p className={styles.muted}>전체·공식·연습 구분은 이 목록에만 적용돼요.</p>
            <RunList runs={data.runs.items} go={go} filtered={difficulty !== 'ALL' || mode !== 'ALL'} />
            {data.runs.total > 0 && (
              <nav className={styles.pager} aria-label="최근 경기 페이지">
                <button type="button" disabled={loading || page <= 1} onClick={() => onChange({ mode, page: page - 1 })}>이전</button>
                <span>{page} / {pages}</span>
                <button type="button" disabled={loading || page >= pages} onClick={() => onChange({ mode, page: page + 1 })}>다음</button>
              </nav>
            )}
          </section>
        </>
      )}
    </>
  )
}

function Summary({ summary }) {
  const { ranked } = summary
  return (
    <section className={`pq-card ${styles.performance}`} aria-label="통계">
      <h2>공식 도전 성과</h2>
      <dl className={styles.metrics}>
        <div><dt>누적 공식 점수</dt><dd>{formatScore(ranked.total_score)}</dd></div>
        <div><dt>성공</dt><dd>{count(ranked.cleared_count)}번</dd></div>
        <div><dt>클리어율</dt><dd>{ranked.finished_count ? formatRate(ranked.clear_rate) : '—'}</dd></div>
        <div><dt>최고 점수</dt><dd>{formatScore(ranked.best_score)}</dd></div>
        <div><dt>최단 클리어</dt><dd>{formatDuration(ranked.fastest_clear_ms)}</dd></div>
      </dl>
      <details className={styles.breakdown}>
        <summary>전체·공식·연습 상세 통계</summary>
        <table className={styles.table}>
          <thead>
            <tr><th scope="col">항목</th><th scope="col">전체</th><th scope="col">공식</th><th scope="col">연습</th></tr>
          </thead>
          <tbody>
            {STAT_ROWS.map(([label, value]) => (
              <tr key={label}>
                <th scope="row">{label}</th>
                <td>{value(summary.all)}</td>
                <td>{value(summary.ranked)}</td>
                <td>{value(summary.practice)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </details>
    </section>
  )
}

function RunList({ runs, go, filtered }) {
  if (runs.length === 0) {
    return (
      <p className={styles.empty}>
        {filtered ? '조건에 맞는 경기가 없어요.' : '아직 끝낸 경기가 없어요. 첫 문제에 도전해보세요.'}
      </p>
    )
  }
  return (
    <ul className={styles.runs}>
      {runs.map((run) => (
        <li key={run.run_id}>
          <button type="button" onClick={() => go('result', { runId: run.run_id })}>
            <span className={styles.badges}>
              <span className={styles.badgeStatus} data-status={run.run_status}>{STATUS[run.run_status].label}</span>
              <span className={styles.badge}>{run.difficulty}</span>
              <span className={run.is_ranked ? styles.badgeRanked : styles.badge}>{modeLabel(run.is_ranked)}</span>
            </span>
            <span className={styles.runFacts}>
              <strong>{formatScore(run.score)}</strong>
              <span>제출 {run.attempts_used}번</span>
              <span>{formatDuration(run.duration_ms)}</span>
              <span>{run.xp_awarded} XP</span>
              <time dateTime={run.finished_at}>{formatDate(run.finished_at)}</time>
            </span>
          </button>
        </li>
      ))}
    </ul>
  )
}
