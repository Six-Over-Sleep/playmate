import PliSpot from '../event/PliSpot'
import { useEffect, useRef, useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import { apiRequest } from '../../services/apiClient'
import { getApiUrl } from '../../config/api'
import { sharedLiveFeed, createRefreshGate } from './gameOverviewLive'
import { GAMES, findGame, difficultyLabel, number, rate, duration, rankValue, resultLabels, outcomeLabel, pageInfo, rankingPath, recordsPath, overallRankingPath, RANKING_PERIODS } from './gameOverviewModel'
import './gameOverview.css'

// Created lazily in the browser, and released when the last dashboard hook unmounts.
function overviewFeed() {
  return sharedLiveFeed({ document, window,
    open: () => new EventSource(getApiUrl('/gamezone/events'), { withCredentials: true }),
  })
}

function useOverviewData(path) {
  const [state, setState] = useState(null)
  const retryRef = useRef(null)
  useEffect(() => {
    const controller = new AbortController()
    let authFailed = false
    const gate = createRefreshGate(async () => {
      if (authFailed || document.visibilityState === 'hidden') return
      try {
        const data = await apiRequest(path, { signal: controller.signal, cache: 'no-store' })
        if (!controller.signal.aborted) setState({ path, data, updatedAt: Date.now() })
      } catch (error) {
        if (controller.signal.aborted) return
        authFailed = error.status === 401 || error.status === 403
        setState(previous => ({ ...(previous?.path === path && !authFailed ? previous : {}), path, error: error.message }))
      }
    }, { gap: 3000 + Math.floor(Math.random() * 1000) })
    retryRef.current = () => { authFailed = false; gate.refresh(true) }
    const unsubscribe = overviewFeed().subscribe(() => {
      if (!authFailed && document.visibilityState !== 'hidden') gate.refresh()
    })
    gate.refresh(true)
    return () => { unsubscribe(); gate.stop(); controller.abort(); retryRef.current = null }
  }, [path])
  return { ...(state?.path === path ? state : { loading: true }), retry: () => retryRef.current?.() }
}

const updatedTime = new Intl.DateTimeFormat('ko-KR', { timeZone: 'Asia/Seoul', hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false })
function DataState({ state }) {
  if (state.loading) return <div className="pq-card go-empty" role="status">기록을 불러오는 중입니다…</div>
  if (state.error) return <div className="pq-card pq-error" role="alert"><span>{state.data ? '갱신 실패 · 마지막으로 조회한 기록을 표시합니다. ' : ''}{state.error}</span><button type="button" onClick={state.retry}>다시 조회</button></div>
  return <div className="go-live-bar"><span>자동 갱신 · 마지막 조회 {state.updatedAt ? updatedTime.format(new Date(state.updatedAt)) : '—'}</span><button type="button" onClick={state.retry}>새로고침</button></div>
}

function useGameSelection() {
  const [params, setParams] = useSearchParams()
  const game = findGame(params.get('game'))?.id ?? ''
  function select(id) {
    setParams(previous => {
      const next = new URLSearchParams(previous)
      if (findGame(id)) next.set('game', id)
      else next.delete('game')
      return next
    })
  }
  return [game, select]
}

function Select({ label, value, onChange, options }) {
  return <label className="go-select"><span>{label}</span><select className="pq-select" value={value} onChange={e => onChange(e.target.value)}>{options.map(([id, text]) => <option key={id} value={id}>{text}</option>)}</select></label>
}

function GameTitle({ game }) {
  return <span className="go-title"><span className="go-icon" aria-hidden="true">{game.icon}</span><span>{game.title}</span></span>
}

function Pagination({ total, offset, limit, onChange }) {
  const page = pageInfo(total, offset, limit)
  return <nav className="go-pages" aria-label="페이지 이동"><button type="button" disabled={!page.previous} onClick={() => onChange(Math.max(0, offset - limit))}>이전</button><span>{page.current} / {page.pages}</span><button type="button" disabled={!page.next} onClick={() => onChange(offset + limit)}>다음</button></nav>
}

function RankCard({ game, group, onOpen }) {
  return <button type="button" className="pq-card go-rank-card" onClick={onOpen} aria-label={`${game.title} 상세 랭킹 보기`}>
    <span className="go-card-head"><GameTitle game={game} /><span className="go-tag">TOP 5</span></span>
    <span className="go-muted">{game.metric} · {difficultyLabel(group.difficulty)}{group.scope_type === 'provisional' ? ' · 잠정' : ''}</span>
    <span className="go-rank-list">
      {group.items.length === 0 ? <span className="go-empty">아직 등록된 순위가 없습니다.</span> : group.items.slice(0, 5).map((item, i) => <span key={i} className={`go-rank-row${item.is_me ? ' go-me' : ''}`}><span className={`go-position go-place-${item.rank}`}>{item.rank}</span><span className="go-nickname">{item.nickname}{item.is_me ? ' (나)' : ''}</span><strong>{rankValue(game.id, item)}</strong></span>)}
    </span>
    <span className="go-card-foot">전체 순위 보기 <span aria-hidden="true">›</span></span>
  </button>
}

function RankingDetail({ game, period, scope }) {
  const [difficulty, setDifficulty] = useState(game.defaultDifficulty)
  const [offset, setOffset] = useState(0)
  const state = useOverviewData(rankingPath(game.id, { period, scope, difficulty, offset }))
  const group = state.data?.ranking
  const options = [['EASY','초급'],['NORMAL','중급'],['HARD','고급']]
  if (game.defaultDifficulty === 'ALL') options.unshift(['ALL','전체 난이도'])
  return <>
    <div className="pq-between"><h2><GameTitle game={game} /></h2><Select label="난이도" value={difficulty} onChange={value => { setDifficulty(value); setOffset(0) }} options={options} /></div>
    <p className="go-muted">{game.metric}{game.id === 'typing' || game.id === 'maze' ? ' · 잠정 랭킹 (자동 입력 등 조작 가능성 검증 전)' : ''}</p>
    <DataState state={state} />
    {group && <>
      <div className="pq-card go-my-rank pli-relative-anchor"><span>나의 순위</span><strong>{group.me ? `${number(group.me.rank)}위` : '순위 없음'}</strong><span>{group.me ? rankValue(game.id, group.me) : '집계 대상 기록이 없습니다.'}</span>{game.id === 'python-block' && <PliSpot spot="shuffle-ranking" placement="ranking" />}</div>
      <article className="pq-card"><div className="pq-between"><h2>전체 순위</h2><small>참여 {number(group.total_participants)}명</small></div>
        {group.items.length ? <div className="pq-table-scroll"><table className="pq-stats-table go-table"><thead><tr><th scope="col">순위</th><th scope="col">닉네임</th><th scope="col">기록</th>{game.id === 'coding-battle' && <th scope="col">승률</th>}{game.id === 'linux' && <th scope="col">시간</th>}</tr></thead><tbody>{group.items.map((item,i) => <tr key={i} className={item.is_me ? 'go-me' : undefined}><td>{number(item.rank)}</td><th scope="row">{item.nickname}{item.is_me ? ' (나)' : ''}</th><td>{rankValue(game.id,item)}</td>{game.id === 'coding-battle' && <td>{rate(item.win_rate)}</td>}{game.id === 'linux' && <td>{duration(item.duration_ms)}</td>}</tr>)}</tbody></table></div> : <p className="go-empty">해당 조건의 순위가 없습니다.</p>}
        <Pagination total={group.total_participants} offset={offset} limit={state.data.limit} onChange={setOffset} />
      </article>
    </>}
  </>
}

function RankingOverview({ period, scope, onOpen }) {
  const state = useOverviewData(rankingPath('', { period, scope }))
  return <><DataState state={state} />{state.data && <div className="go-grid">{GAMES.map(game => {
    const group = state.data.games.find(item => item.game === game.id)
    return group && <RankCard key={game.id} game={game} group={group} onOpen={() => onOpen(game.id)} />
  })}</div>}</>
}

function OverallRanking({ period, scope }) {
  const [expanded, setExpanded] = useState(false)
  const [offset, setOffset] = useState(0)
  const limit = expanded ? 20 : 5

  const state = useOverviewData(
    overallRankingPath({ period, scope, limit, offset })
  )

  const data = state.data
  const periodLabel = RANKING_PERIODS.find(
    ([id]) => id === period
  )?.[1]

  function toggleExpanded() {
    setOffset(0)
    setExpanded(value => !value)
  }

  return (
    <article className="pq-card go-overall">
      <header className="go-overall-header">
        <div className="go-overall-heading">
          <span className="go-trophy" aria-hidden="true">
            🏆
          </span>
          <div>
            <h2>{periodLabel} 종합 랭킹</h2>
            <small>게임 6종 획득 XP 기준</small>
          </div>
        </div>
        <span className="go-tag">
          {expanded ? '전체 순위' : 'TOP 5'}
        </span>
      </header>

      <DataState state={state} />

      {data && <>
        <div className="go-overall-summary">
          참여 {number(data.total_participants)}명
        </div>

        {data.items.length ? (
          <ol className="go-overall-list">
            {data.items.map((item, index) => (
              <li
                key={`${offset}:${index}`}
                className={
                  `go-overall-row${item.is_me ? ' go-me' : ''}`
                }
              >
                <span
                  className={
                    `go-overall-position go-place-${item.rank}`
                  }
                >
                  {number(item.rank)}
                </span>
                <span className="go-overall-nickname">
                  {item.nickname}
                  {item.is_me ? ' (나)' : ''}
                </span>
                <strong>{number(item.xp)} XP</strong>
              </li>
            ))}
          </ol>
        ) : (
          <p className="go-empty">
            해당 기간의 게임 XP 기록이 없습니다.
          </p>
        )}

        <div className="go-my-rank go-overall-me">
          <span>나의 순위</span>
          <strong>
            {data.me ? `${number(data.me.rank)}위` : '순위 없음'}
          </strong>
          <span>
            {data.me
              ? `${number(data.me.xp)} XP`
              : '집계 대상 기록이 없습니다.'}
          </span>
        </div>

        {expanded && (
          <Pagination
            total={data.total_participants}
            offset={offset}
            limit={data.limit}
            onChange={setOffset}
          />
        )}

        <button
          type="button"
          className="go-overall-more"
          aria-expanded={expanded}
          onClick={toggleExpanded}
        >
          {expanded ? 'TOP 5만 보기' : '전체 순위 보기'}
          <span aria-hidden="true">{expanded ? ' −' : ' ›'}</span>
        </button>
      </>}
    </article>
  )
}

export function GameRankings() {
  const [selected, select] = useGameSelection()
  const [period, setPeriod] = useState('week')
  const [scope, setScope] = useState('all')
  return <section className="pq-panel go-panel" aria-label="게임 랭킹">
    <header className="pq-heading"><h1>게임 랭킹</h1><p>6개 게임의 상위 기록을 확인하고 새로운 기록에 도전해 보세요.</p></header>
    {selected && <div><button type="button" onClick={() => select('')}>← 전체 게임 랭킹</button></div>}
    <div className="go-filters"><Select label="소속" value={scope} onChange={setScope} options={[["all","전체"],["institution","내 교육기관"],["cohort","내 기수"]]} /><div className="go-period-tabs" role="group" aria-label="랭킹 집계 기간">
      {RANKING_PERIODS.map(([id, label]) => (
        <button
          type="button"
          key={id}
          aria-pressed={period === id}
          className={period === id ? 'go-period-active' : ''}
          onClick={() => setPeriod(id)}
        >
          {label}
        </button>
      ))}
    </div></div>
    {selected ? <RankingDetail key={`${selected}:${period}:${scope}`} game={findGame(selected)} period={period} scope={scope} /> : <>
      <OverallRanking
        key={`${period}:${scope}`}
        period={period}
        scope={scope}
      />
      <h2>게임별 랭킹</h2>
      <p className="go-muted">타자·미로·리눅스·IT 퀴즈는 중급 기준이며, 타자·미로는 잠정 랭킹입니다. 카드를 눌러 전체 순위를 확인하세요.</p><RankingOverview period={period} scope={scope} onOpen={select} /></>}
  </section>
}

function StatCard({ game, stat, onOpen }) {
  const labels = resultLabels(game.id)
  const percentage = stat.win_rate
  return <button type="button" className="pq-card go-stat-card" onClick={onOpen} aria-label={`${game.title} 게임 기록 보기`}>
    <span className="go-card-head"><GameTitle game={game} /><small>{number(stat.total)}회</small></span>
    <span className="go-stat-body"><span className="go-ring" style={{ '--go-rate': `${percentage ?? 0}%` }}><span><strong>{rate(percentage)}</strong><small>{labels.rate}</small></span></span><span className="go-counts"><span><span>{labels.win}</span><strong className="go-win">{number(stat.wins)}회</strong></span><span><span>{labels.loss}</span><strong>{number(stat.losses)}회</strong></span>{game.id === 'coding-battle' && <span><span>무승부</span><strong>{number(stat.draws)}회</strong></span>}<span><span>획득 XP</span><strong>{number(stat.xp)}</strong></span></span></span>
    <span className="go-muted">연습 {number(stat.practice_count)}회 포함</span><span className="go-card-foot">상세 게임 기록 <span aria-hidden="true">›</span></span>
  </button>
}

function RecordList({ game }) {
  const [offset, setOffset] = useState(0)
  const state = useOverviewData(recordsPath(game, offset))
  const data = state.data
  const dateFormat = new Intl.DateTimeFormat('ko-KR', { dateStyle: 'short', timeStyle: 'short', timeZone: 'Asia/Seoul' })
  return <article className="pq-card"><h2>최근 플레이 기록</h2><DataState state={state} />{data && <>
    {data.items.length ? <div className="pq-table-scroll"><table className="pq-stats-table go-table"><thead><tr>{['게임','난이도','결과','소요 시간','플레이 일시'].map(label => <th key={label} scope="col">{label}</th>)}</tr></thead><tbody>{data.items.map(item => <tr key={`${item.game}:${item.match_id}`}><th scope="row">{findGame(item.game)?.title ?? item.game}{item.practice && <small className="go-practice">연습</small>}</th><td>{difficultyLabel(item.difficulty)}</td><td className={item.outcome === 'WIN' ? 'go-win' : undefined}>{outcomeLabel(item.game,item.outcome)}</td><td>{duration(item.duration_ms)}</td><td>{item.finished_at && Number.isFinite(Date.parse(item.finished_at)) ? dateFormat.format(new Date(item.finished_at)) : '—'}</td></tr>)}</tbody></table></div> : <p className="go-empty">아직 저장된 플레이 기록이 없습니다.</p>}
    <Pagination total={data.total} offset={offset} limit={data.limit} onChange={setOffset} />
  </>}</article>
}

export function GameHistory() {
  const [selected, select] = useGameSelection()
  const state = useOverviewData('/gamezone/me/stats')
  const data = state.data
  return <section className="pq-panel go-panel" aria-label="나의 게임 기록"><header className="pq-heading"><h1>나의 게임 기록</h1><p>게임별 승리·성공 횟수와 승률을 확인해 보세요.</p></header>
    <DataState state={state} />
    {data && <><div className="go-summary">{[['총 플레이',`${number(data.summary.total)}회`],['승리·성공',`${number(data.summary.wins)}회`],['전체 성공률',rate(data.summary.win_rate)],['게임 XP',`${number(data.summary.xp)} XP`]].map(([label,value]) => <div className="pq-card" key={label}><small>{label}</small><strong>{value}</strong></div>)}</div>
      <p className="go-muted">저장·확정된 경기 기준입니다. 연습 기록을 포함하며 취소된 경기는 제외됩니다. 과거에 저장되지 않은 경기는 복원되지 않으며, XP는 전체 지급 원장 기준입니다.</p>
      <h2>게임별 전적</h2><div className="go-grid pli-grid-anchor"><PliSpot spot="game-records" placement="records" />{GAMES.map(game => {const stat = data.games.find(item => item.game === game.id); return stat && <StatCard key={game.id} game={game} stat={stat} onOpen={() => select(game.id)} />})}</div>
      <div className="pq-between"><h2>{selected ? findGame(selected).title : '전체 게임'} 플레이 내역</h2><Select label="게임 선택" value={selected} onChange={select} options={[["","전체 게임"], ...GAMES.map(game => [game.id,game.title])]} /></div>
      <RecordList key={selected} game={selected} />
    </>}
  </section>
}
