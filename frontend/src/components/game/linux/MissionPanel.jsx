import Icon from './icons'

const DIFF_CLASS = { EASY: 'is-easy', NORMAL: 'is-normal', HARD: 'is-hard' }

/** 미션 패널. 목표 달성 여부는 서버가 가상 환경 상태로 계산해 보내 준 값만 표시한다(자동 검증). */
export default function MissionPanel({
  mission, mode, official, xpPolicy, busy, onHint, onReset, onSkip, onFinish, onNext, onShowResult, hasResult,
  onOpenManual, collapsed, onToggle, timeAttack,
}) {
  if (mode === 'PRACTICE') {
    return (
      <div className="lq-mission">
        <div className="lq-mission-head">
          <span className="lq-chip">FREE PRACTICE</span>
          <h3>자유 실습</h3>
        </div>
        <p className="lq-mission-story">
          미션과 시간 제한 없이 명령어를 자유롭게 연습하는 공간입니다. 점수와 XP는 지급되지 않습니다.
        </p>
        <ul className="lq-practice-ideas">
          <li><code>mkdir -p lab/src && cd lab</code> 폴더 만들고 이동</li>
          <li><code>echo &quot;hello&quot; &gt; a.txt</code> · <code>cat a.txt</code> 파일 쓰기/읽기</li>
          <li><code>chmod +x run.sh</code> · <code>./run.sh</code> 권한</li>
          <li><code>grep ERROR /var/log/playmate/app.log | wc -l</code> 로그 검색</li>
          <li><code>ps aux</code> · <code>kill PID</code> · <code>systemctl status playmate-api</code></li>
          <li><code>tar -czf lab.tar.gz lab</code> 압축</li>
        </ul>
        <div className="lq-mission-actions">
          <button type="button" className="lq-btn" onClick={onReset} disabled={busy}>
            <Icon name="reset" size={16} />실습 환경 초기화
          </button>
          <button type="button" className="lq-btn ghost" onClick={() => onOpenManual()}>
            <Icon name="manual" size={16} />매뉴얼 열기
          </button>
        </div>
      </div>
    )
  }
  if (!mission) return <div className="lq-mission"><p>미션을 불러오는 중…</p></div>
  const { stage, objectives = [], cleared, hints = [], hints_used: hintsUsed = 0 } = mission
  const done = objectives.filter((o) => o.done).length
  const pct = objectives.length ? Math.round((done / objectives.length) * 100) : 0
  const hintLeft = stage.hint_count - hintsUsed
  const xp = xpPolicy?.[stage.difficulty]

  return (
    <div className={`lq-mission ${DIFF_CLASS[stage.difficulty] || ''}`}>
      <div className="lq-mission-head">
        <span className={`lq-chip ${DIFF_CLASS[stage.difficulty]}`}>
          {stage.difficulty} · STAGE {String(stage.order).padStart(2, '0')}
        </span>
        {mode === 'TIME_ATTACK' && <span className="lq-chip is-ta">TIME ATTACK {mission.index + 1}/{mission.total}</span>}
        {!official && <span className="lq-chip is-unofficial">비공식</span>}
        <button type="button" className="lq-icon-btn lq-collapse" onClick={onToggle} aria-expanded={!collapsed} aria-label={collapsed ? '미션 펼치기' : '미션 접기'}>
          <Icon name="chevron" size={16} className={collapsed ? '' : 'is-open'} />
        </button>
        <h3>{stage.title}</h3>
      </div>
      {!collapsed && (
        <>
          <div className="lq-mail">
            <div className="lq-mail-from">
              <span className="lq-avatar" aria-hidden="true">{stage.sender.slice(0, 1)}</span>
              <div>
                <strong>{stage.sender}</strong>
                <span>{stage.sender_role}</span>
              </div>
            </div>
            <p className="lq-mission-story">{stage.story}</p>
            {stage.simulated_note && <p className="lq-sim-note">{stage.simulated_note}</p>}
          </div>

          <div className="lq-progress" aria-label={`진행률 ${pct}%`}>
            <div className="lq-progress-head"><span>완료 조건</span><span>{done}/{objectives.length}</span></div>
            <div className="lq-progress-track"><span style={{ width: `${pct}%` }} /></div>
          </div>
          <ol className="lq-objectives">
            {objectives.map((objective) => (
              <li key={objective.id} className={objective.done ? 'is-done' : ''}>
                <span className="lq-check" aria-hidden="true">{objective.done && <Icon name="check" size={14} />}</span>
                <span>{objective.text}</span>
                <span className="lq-visually-hidden">{objective.done ? '완료' : '미완료'}</span>
              </li>
            ))}
          </ol>

          <div className="lq-reward">
            <span>기본 점수 <strong>{stage.base_score}</strong></span>
            {mode === 'STORY' && (
              <span>
                XP{' '}
                <strong>
                  {!official ? '비공식 미지급' : xp ? `+${xp} (최초 클리어)` : '연동 정책 없음'}
                </strong>
              </span>
            )}
            {mode === 'TIME_ATTACK' && timeAttack}
          </div>

          <div className="lq-learn">
            <span>학습 명령어</span>
            <div>
              {stage.commands.map((cmd) => (
                <button key={cmd} type="button" className="lq-cmd-chip" onClick={() => onOpenManual(cmd.split(' ')[0])}>{cmd}</button>
              ))}
            </div>
          </div>

          {hints.length > 0 && (
            <ol className="lq-hints" aria-label="힌트">
              {hints.map((hint, index) => <li key={index}><strong>힌트 {index + 1}</strong>{hint}</li>)}
            </ol>
          )}

          <div className="lq-mission-actions">
            {!cleared && (
              <button type="button" className="lq-btn" onClick={onHint} disabled={busy || hintLeft <= 0}>
                <Icon name="hint" size={16} />
                힌트 보기 ({hintLeft}) <small>-10점</small>
              </button>
            )}
            {!cleared && (
              <button type="button" className="lq-btn ghost" onClick={onReset} disabled={busy}>
                <Icon name="reset" size={16} />재시작
              </button>
            )}
            {mode === 'TIME_ATTACK' && !cleared && (
              <button type="button" className="lq-btn ghost" onClick={onSkip} disabled={busy}>건너뛰기</button>
            )}
            {mode === 'TIME_ATTACK' && !hasResult && (
              <button type="button" className="lq-btn ghost" onClick={onFinish} disabled={busy}>지금 종료하고 기록 확정</button>
            )}
            {cleared && hasResult && (
              <button type="button" className="lq-btn primary" onClick={onShowResult}>결과 보기</button>
            )}
            {cleared && onNext && (
              <button type="button" className="lq-btn primary" onClick={onNext}>다음 스테이지</button>
            )}
          </div>
          <p className="lq-auto-verify">명령을 실행할 때마다 서버가 가상 환경의 상태를 확인해 자동으로 검증합니다.</p>
        </>
      )}
    </div>
  )
}
