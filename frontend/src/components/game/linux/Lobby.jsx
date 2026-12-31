import PliSpot from '../../event/PliSpot'
import { useEffect, useMemo, useRef, useState } from 'react'

import Icon from './icons'
import { linuxQuestApi } from './linuxQuestApi'

const TYPED = [
  ['player@playmate:~$ ', 'ssh player@prod-api-01'],
  ['', 'Welcome to Ubuntu 24.04 LTS (PLAYMATE Virtual Lab)'],
  ['player@prod-api-01:~$ ', 'systemctl status playmate-api'],
  ['', '● playmate-api.service - PLAYMATE API'],
  ['', '     Active: \u001bfailed (Result: exit-code)'],
  ['player@prod-api-01:~$ ', 'grep ERROR /var/log/playmate/api.log | wc -l'],
  ['', '12'],
  ['player@prod-api-01:~$ ', ''],
]

const DIFF_CLASS = { EASY: 'is-easy', NORMAL: 'is-normal', HARD: 'is-hard' }
const ACH_DESC = {
  LQ_FIRST_COMMAND: '첫 명령어 실행', LQ_HELLO_LINUX: '첫 미션 완료', LQ_FILE_MASTER: '파일 관리 종합 실습 완료',
  LQ_PERMISSION_MASTER: '권한 미션 완료', LQ_LOG_DETECTIVE: '로그 분석 미션 완료', LQ_PROCESS_MANAGER: '프로세스 미션 완료',
  LQ_LINUX_ENGINEER: 'NORMAL 전체 완료', LQ_DEVOPS_MASTER: 'HARD 전체 완료', LQ_TERMINAL_LEGEND: '30개 스테이지 완료',
}

function useReducedMotion() {
  const [reduced, setReduced] = useState(() => window.matchMedia?.('(prefers-reduced-motion: reduce)').matches ?? false)
  useEffect(() => {
    const media = window.matchMedia?.('(prefers-reduced-motion: reduce)')
    if (!media) return undefined
    const update = () => setReduced(media.matches)
    media.addEventListener('change', update)
    return () => media.removeEventListener('change', update)
  }, [])
  return reduced
}

function HeroTerminal() {
  const reduced = useReducedMotion()
  const [count, setCount] = useState(reduced ? TYPED.length : 0)
  const [chars, setChars] = useState(0)
  useEffect(() => {
    if (reduced) {
      setCount(TYPED.length)
      return undefined
    }
    if (count >= TYPED.length) return undefined
    const [prompt, text] = TYPED[count]
    const typing = Boolean(prompt)
    const timer = setTimeout(() => {
      if (typing && chars < text.length) setChars((c) => c + 1)
      else {
        setCount((c) => c + 1)
        setChars(0)
      }
    }, typing ? (chars < text.length ? 55 : 420) : 260)
    return () => clearTimeout(timer)
  }, [count, chars, reduced])

  const shown = TYPED.slice(0, count)
  const current = count < TYPED.length ? TYPED[count] : null
  return (
    <div className="lq-hero-term" aria-hidden="true">
      <div className="lq-hero-term-bar"><span /><span /><span /><em>player@playmate: ~</em></div>
      <pre>
        {shown.map(([prompt, text], index) => (
          <div key={index} className={text.includes('\u001b') ? 'lq-red' : ''}>
            {prompt && <span className="lq-prompt-user">{prompt}</span>}{text.replace('\u001b', '')}
          </div>
        ))}
        {current && (
          <div>
            {current[0] && <span className="lq-prompt-user">{current[0]}</span>}
            {current[1].slice(0, chars)}<span className="lq-cursor"> </span>
          </div>
        )}
      </pre>
    </div>
  )
}

function Rankings({ difficulty }) {
  const [data, setData] = useState(null)
  const [error, setError] = useState('')
  useEffect(() => {
    const controller = new AbortController()
    setData(null)
    setError('')
    linuxQuestApi.rankings(difficulty, controller.signal)
      .then(setData)
      .catch((err) => { if (err.name !== 'AbortError') setError(err.message) })
    return () => controller.abort()
  }, [difficulty])
  if (error) return <p className="lq-dim">랭킹을 불러오지 못했습니다: {error}</p>
  if (!data) return <p className="lq-dim">랭킹을 불러오는 중…</p>
  if (!data.official) return <p className="lq-dim">공식 기록 저장소가 준비되면 서버 검증 기록으로 랭킹이 집계됩니다.</p>
  return (
    <div className="lq-ranking">
      <table>
        <caption>{difficulty} 타임어택 랭킹 (서버 검증 기록)</caption>
        <thead><tr><th scope="col">순위</th><th scope="col">닉네임</th><th scope="col">클리어</th><th scope="col">점수</th><th scope="col">시간</th></tr></thead>
        <tbody>
          {data.items.length === 0 && <tr><td colSpan={5}>아직 기록이 없습니다. 첫 번째 기록의 주인공이 되어 보세요.</td></tr>}
          {data.items.map((row) => (
            <tr key={row.rank} className={row.is_me ? 'is-me' : ''}>
              <td>{row.rank}</td><td>{row.nickname}</td><td>{row.cleared_count}</td><td>{row.score}</td>
              <td>{row.duration_ms != null ? `${(row.duration_ms / 1000).toFixed(1)}s` : '—'}</td>
            </tr>
          ))}
        </tbody>
      </table>
      {data.me && data.me.rank > 50 && <p className="lq-dim">내 순위: {data.me.rank}위 · {data.me.score}점</p>}
    </div>
  )
}

export default function Lobby({ catalog, progress, onStart, onResume, resumeLabel, starting, notice }) {
  const [tab, setTab] = useState('STORY')
  const [difficulty, setDifficulty] = useState('EASY')
  const modesRef = useRef(null)
  const records = useMemo(() => Object.fromEntries((progress?.stages ?? []).map((r) => [r.stage_id, r])), [progress])
  const taBest = useMemo(() => Object.fromEntries((progress?.time_attack ?? []).map((r) => [r.difficulty, r])), [progress])
  const earned = new Set(progress?.achievements ?? [])
  const selected = catalog.difficulties.find((d) => d.key === difficulty)

  const scrollToModes = () => modesRef.current?.scrollIntoView({ behavior: 'smooth', block: 'start' })
  const officialNote = !progress?.official
    ? '공식 기록 저장소(DB 마이그레이션 079)가 아직 준비되지 않아 비공식 연습 모드로 플레이됩니다. 점수·XP·랭킹은 저장되지 않습니다.'
    : progress.reason === 'NO_COHORT'
      ? '기수 등록이 확인된 회원만 공식 기록을 남길 수 있어 비공식 연습 모드로 플레이됩니다.'
      : null

  return (
    <div className="lq-lobby">
      <section className="lq-hero pli-relative-anchor">
        <div className="lq-hero-copy">
          <p className="lq-online"><span className="lq-pulse" aria-hidden="true" />SYSTEM ONLINE</p>
          <h1 className="lq-logo">LINUX<span>QUEST</span></h1>
          <p className="lq-slogan">Master the Terminal.</p>
          <p className="lq-hero-sub">터미널에서 시작하는 개발자의 여정</p>
          <p className="lq-hero-desc">리눅스 서버에 접속하여 미션을 해결하세요. 신입 개발자부터 시니어 DevOps 엔지니어까지, 실제 업무처럼 주어지는 30개의 미션이 기다립니다.</p>
          <div className="lq-hero-actions">
            <button type="button" className="lq-btn primary lg" onClick={scrollToModes}>게임 시작</button>
            <button type="button" className="lq-btn lg" onClick={onResume} disabled={!resumeLabel || starting}>
              이어하기{resumeLabel ? <small>{resumeLabel}</small> : null}
            </button>
          </div>
          <p className="lq-hero-safe">모든 명령은 학습용 가상 리눅스 엔진에서만 처리되며, 실제 서버 셸에서는 실행되지 않습니다.</p>
        </div>
        <HeroTerminal />
        <PliSpot spot="linux-lobby" placement="linux" />
      </section>

      {(officialNote || notice) && <p className="lq-banner" role="status">{notice || officialNote}</p>}

      <section className="lq-modes" ref={modesRef} aria-labelledby="lq-modes-title">
        <h2 id="lq-modes-title">게임 모드</h2>
        <div className="lq-tabs" role="tablist" aria-label="게임 모드">
          {[['STORY', '스토리 모드', '30개 실무 미션'], ['PRACTICE', '자유 실습', '제한 없는 연습'], ['TIME_ATTACK', '타임어택', '제한 시간 도전']].map(([key, label, sub]) => (
            <button key={key} type="button" role="tab" aria-selected={tab === key} className={tab === key ? 'is-active' : ''} onClick={() => setTab(key)}>
              <strong>{label}</strong><span>{sub}</span>
            </button>
          ))}
        </div>

        {tab !== 'PRACTICE' && (
          <div className="lq-diff-grid" role="radiogroup" aria-label="난이도 선택">
            {catalog.difficulties.map((d) => {
              const cleared = d.stages.filter((s) => records[s.id]).length
              const best = d.stages.reduce((sum, s) => sum + (records[s.id]?.best_score ?? 0), 0)
              const ta = taBest[d.key]
              return (
                <button
                  key={d.key}
                  type="button"
                  role="radio"
                  aria-checked={difficulty === d.key}
                  className={`lq-diff-card ${DIFF_CLASS[d.key]}${difficulty === d.key ? ' is-selected' : ''}`}
                  onClick={() => setDifficulty(d.key)}
                >
                  <span className="lq-diff-key">{d.key}</span>
                  <strong>{d.title}</strong>
                  <span className="lq-diff-label">{d.label}</span>
                  <span className="lq-diff-focus">{d.focus}</span>
                  {tab === 'STORY' ? (
                    <>
                      <span className="lq-diff-progress">
                        <span style={{ width: `${(cleared / d.stages.length) * 100}%` }} />
                      </span>
                      <span className="lq-diff-meta">
                        <span>클리어 {cleared}/{d.stages.length}</span>
                        <span>최고 점수 합계 {best}</span>
                      </span>
                    </>
                  ) : (
                    <span className="lq-diff-meta">
                      <span>{d.time_attack.stage_count}개 미션 · {Math.round(d.time_attack.seconds / 60)}분</span>
                      <span>최고 기록 {ta ? `${ta.cleared_count}개 · ${ta.score}점` : '—'}</span>
                    </span>
                  )}
                  <span className="lq-diff-estimate">예상 난이도 · {d.estimate}</span>
                  <span className="lq-diff-cmds">{d.commands.map((c) => <code key={c}>{c}</code>)}</span>
                </button>
              )
            })}
          </div>
        )}

        {tab === 'STORY' && selected && (
          <div className="lq-stage-grid">
            {selected.stages.map((stage) => {
              const record = records[stage.id]
              return (
                <article key={stage.id} className={`lq-stage-card ${DIFF_CLASS[selected.key]}${record ? ' is-cleared' : ''}`}>
                  <header>
                    <span className="lq-stage-no">STAGE {String(stage.order).padStart(2, '0')}</span>
                    {record && (
                      <span className="lq-stage-stars" aria-label={`최고 별 ${record.best_stars}개`}>
                        {'★'.repeat(record.best_stars)}{'☆'.repeat(3 - record.best_stars)}
                      </span>
                    )}
                  </header>
                  <h3>{stage.title}</h3>
                  <p className="lq-stage-from">{stage.sender} · {stage.sender_role}</p>
                  <p className="lq-stage-cmds">{stage.commands.map((c) => <code key={c}>{c}</code>)}</p>
                  <footer>
                    <span>{record ? `최고 ${record.best_score}점` : `${stage.base_score}점`}{stage.simulated ? ' · 시뮬레이션' : ''}</span>
                    <button
                      type="button"
                      className="lq-btn primary sm"
                      disabled={starting}
                      onClick={() => onStart({ mode: 'STORY', difficulty: selected.key, stageId: stage.id })}
                      aria-label={`${stage.title} 시작`}
                    >
                      {record ? '다시 하기' : '접속'} <Icon name="chevron" size={14} />
                    </button>
                  </footer>
                </article>
              )
            })}
          </div>
        )}

        {tab === 'PRACTICE' && (
          <div className="lq-practice-card">
            <div>
              <h3>자유 실습 서버</h3>
              <p>미션·시간 제한 없이 파일, 폴더, 권한, 로그 검색, 프로세스, 파이프라인과 리다이렉션을 자유롭게 연습하세요. 언제든 환경을 초기화할 수 있습니다.</p>
              <p className="lq-dim">자유 실습은 점수·XP·랭킹이 없습니다.</p>
            </div>
            <button type="button" className="lq-btn primary lg" disabled={starting} onClick={() => onStart({ mode: 'PRACTICE' })}>실습 서버 접속</button>
          </div>
        )}

        {tab === 'TIME_ATTACK' && selected && (
          <div className="lq-ta-panel">
            <div className="lq-practice-card">
              <div>
                <h3>{selected.key} 타임어택</h3>
                <p>모든 참가자에게 같은 {selected.time_attack.stage_count}개 미션이 같은 순서로 주어집니다. 제한 시간 {Math.round(selected.time_attack.seconds / 60)}분 안에 최대한 많이 해결하세요.</p>
                <p className="lq-dim">순위: 완료 미션 수 → 점수 → 소요 시간. 시간은 서버 시각으로 계산하며 XP는 지급되지 않습니다.</p>
              </div>
              <button type="button" className="lq-btn primary lg" disabled={starting} onClick={() => onStart({ mode: 'TIME_ATTACK', difficulty: selected.key })}>도전 시작</button>
            </div>
            <Rankings difficulty={selected.key} />
          </div>
        )}
      </section>

      <section className="lq-ach" aria-labelledby="lq-ach-title">
        <h2 id="lq-ach-title">업적</h2>
        <ul>
          {catalog.achievements.map((a) => (
            <li key={a.code} className={earned.has(a.code) ? 'is-earned' : ''}>
              <strong>{a.name}</strong>
              <span>{ACH_DESC[a.code]}</span>
              <span className="lq-visually-hidden">{earned.has(a.code) ? '달성' : '미달성'}</span>
            </li>
          ))}
        </ul>
      </section>
    </div>
  )
}
