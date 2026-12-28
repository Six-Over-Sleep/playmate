import { useEffect, useRef } from 'react'

import Icon from './icons'

function formatDuration(ms) {
  if (ms == null) return '—'
  const total = Math.round(ms / 1000)
  const m = Math.floor(total / 60)
  const s = total % 60
  return `${m}:${String(s).padStart(2, '0')}`
}

function xpText(xp, official) {
  if (!official) return '비공식 플레이 — XP 미지급'
  if (!xp) return '—'
  switch (xp.status) {
    case 'AWARDED': return `+${xp.xp} XP 지급 완료${xp.level ? ` (Lv.${xp.level})` : ''}`
    case 'ALREADY': return '이미 XP를 받은 스테이지입니다 (최초 클리어만 지급)'
    case 'DAILY_LIMIT': return '오늘의 LINUX QUEST XP 상한에 도달했습니다'
    case 'UNAVAILABLE': return 'XP 연동 정책이 없어 지급되지 않았습니다'
    case 'NOT_APPLICABLE': return '타임어택은 XP 없이 랭킹에만 반영됩니다'
    default: return 'XP 미지급'
  }
}

const ACH_NAMES = {
  LQ_FIRST_COMMAND: 'First Command', LQ_HELLO_LINUX: 'Hello Linux', LQ_FILE_MASTER: 'File Master',
  LQ_PERMISSION_MASTER: 'Permission Master', LQ_LOG_DETECTIVE: 'Log Detective', LQ_PROCESS_MANAGER: 'Process Manager',
  LQ_LINUX_ENGINEER: 'Linux Engineer', LQ_DEVOPS_MASTER: 'DevOps Master', LQ_TERMINAL_LEGEND: 'Terminal Legend',
}

export default function ResultScreen({ result, onRetry, onNext, onList, onClose }) {
  const ref = useRef(null)
  useEffect(() => { ref.current?.focus() }, [])
  if (!result) return null
  const official = result.official !== false
  const isTA = result.mode === 'TIME_ATTACK'

  return (
    <div className="lq-result-backdrop" role="presentation">
      <section className="lq-result" role="dialog" aria-modal="true" aria-labelledby="lq-result-title" tabIndex={-1} ref={ref}
        onKeyDown={(e) => { if (e.key === 'Escape') onClose() }}>
        <header className="lq-result-head">
          <p className="lq-result-kicker">{isTA ? (result.expired ? 'TIME UP' : 'TIME ATTACK COMPLETE') : 'MISSION CLEAR'}</p>
          <h2 id="lq-result-title">{isTA ? `${result.difficulty} 타임어택` : result.title}</h2>
          {!official && <p className="lq-chip is-unofficial">비공식 연습 결과 — 기록·랭킹·XP 미반영</p>}
          {!isTA && (
            <div className="lq-stars" aria-label={`별 ${result.stars}개`}>
              {[1, 2, 3].map((n) => (
                <span key={n} className={n <= result.stars ? 'is-on' : ''} style={{ animationDelay: `${n * 140}ms` }}>
                  <Icon name="star" size={30} />
                </span>
              ))}
            </div>
          )}
        </header>

        <dl className="lq-result-stats">
          <div><dt>점수</dt><dd>{result.score}</dd></div>
          {isTA ? (
            <>
              <div><dt>클리어</dt><dd>{result.cleared_count}/{result.total}</dd></div>
              <div><dt>시간 보너스</dt><dd>+{result.time_bonus}</dd></div>
            </>
          ) : (
            <div><dt>별</dt><dd>{'★'.repeat(result.stars)}{'☆'.repeat(3 - result.stars)}</dd></div>
          )}
          <div><dt>명령어 수</dt><dd>{result.command_count}</dd></div>
          <div><dt>힌트</dt><dd>{result.hints_used}회</dd></div>
          <div><dt>소요 시간</dt><dd>{formatDuration(result.duration_ms)}</dd></div>
        </dl>
        <p className="lq-result-xp">{xpText(result.xp, official)}</p>
        {result.achievements?.length > 0 && (
          <div className="lq-achievements">
            {result.achievements.map((code) => <span key={code} className="lq-chip is-ach">🏅 {ACH_NAMES[code] || code}</span>)}
          </div>
        )}

        {isTA ? (
          <ol className="lq-ta-stages">
            {result.stages.map((stage) => (
              <li key={stage.stage_id} className={stage.cleared ? 'is-done' : ''}>
                <span>{stage.title}</span>
                <span>{stage.cleared ? `${stage.score}점` : stage.skipped ? '건너뜀' : '미완료'}</span>
              </li>
            ))}
          </ol>
        ) : (
          <>
            {result.learned_commands?.length > 0 && (
              <div className="lq-learn">
                <span>새로 사용한 명령어</span>
                <div>{result.learned_commands.map((c) => <span key={c} className="lq-cmd-chip">{c}</span>)}</div>
              </div>
            )}
            {result.concept && <p className="lq-result-concept">{result.concept}</p>}
            {result.simulated_note && <p className="lq-sim-note">{result.simulated_note}</p>}
            <details className="lq-result-detail" open>
              <summary>내가 입력한 명령어 ({result.history?.length ?? 0})</summary>
              <ol className="lq-result-history">
                {(result.history ?? []).map((item, index) => (
                  <li key={index} className={item.exit_code === 0 ? 'is-ok' : 'is-fail'}>
                    <code>$ {item.command}</code>
                    <span className="lq-exit">exit {item.exit_code}</span>
                    {item.output && <pre>{item.output}</pre>}
                    {item.explanation && <p className="lq-explain">💡 {item.explanation}</p>}
                  </li>
                ))}
              </ol>
            </details>
            <details className="lq-result-detail">
              <summary>추천 해결 방법</summary>
              <pre className="lq-mono">{(result.solution ?? []).map((line) => `$ ${line}`).join('\n')}</pre>
              <p className="lq-dim">같은 결과를 만드는 다른 명령도 정답으로 인정됩니다. 채점은 명령 문자열이 아닌 가상 환경의 최종 상태로 합니다.</p>
            </details>
          </>
        )}

        <footer className="lq-result-actions">
          <button type="button" className="lq-btn ghost" onClick={onList}>스테이지 목록</button>
          <button type="button" className="lq-btn" onClick={onRetry}>다시 도전</button>
          {onNext && <button type="button" className="lq-btn primary" onClick={onNext}>다음 스테이지</button>}
          <button type="button" className="lq-btn ghost" onClick={onClose}>터미널로 돌아가기</button>
        </footer>
      </section>
    </div>
  )
}
