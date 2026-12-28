import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { createPortal } from 'react-dom'

import { FilesApp, ManualApp, MonitorApp, SettingsApp } from './Apps'
import Icon from './icons'
import MissionPanel from './MissionPanel'
import ResultScreen from './ResultScreen'
import Terminal, { makeLine } from './Terminal'
import Window from './Window'

const APPS = [
  { id: 'terminal', title: 'Terminal', label: '터미널', icon: 'terminal' },
  { id: 'files', title: 'Files', label: '파일', icon: 'files' },
  { id: 'mission', title: 'Mission', label: '미션', icon: 'mission' },
  { id: 'manual', title: 'Manual', label: '매뉴얼', icon: 'manual' },
  { id: 'monitor', title: 'System Monitor', label: '모니터', icon: 'monitor' },
  { id: 'settings', title: 'Settings', label: '설정', icon: 'settings' },
]
const SETTINGS_KEY = 'linux-quest-settings'
const MOBILE_QUERY = '(max-width: 900px)'

function loadSettings() {
  try {
    const saved = JSON.parse(localStorage.getItem(SETTINGS_KEY) || '{}')
    return {
      fontSize: Number.isFinite(saved.fontSize) ? Math.min(20, Math.max(12, saved.fontSize)) : 14,
      theme: saved.theme === 'black' ? 'black' : 'aubergine',
      reduceMotion: Boolean(saved.reduceMotion),
    }
  } catch {
    return { fontSize: 14, theme: 'aubergine', reduceMotion: false }
  }
}

function initialFrames(width, height) {
  const w = Math.max(width, 900)
  const h = Math.max(height, 560)
  const missionW = Math.min(400, Math.round(w * 0.3))
  const termW = w - missionW - 56
  return {
    terminal: { x: 16, y: 16, w: termW, h: h - 32, z: 3, open: true, min: false, max: false },
    mission: { x: termW + 32, y: 16, w: missionW, h: h - 32, z: 2, open: true, min: false, max: false },
    files: { x: 80, y: 60, w: Math.min(820, w - 160), h: Math.min(520, h - 100), z: 1, open: false, min: false, max: false },
    manual: { x: 120, y: 50, w: Math.min(760, w - 200), h: Math.min(540, h - 80), z: 1, open: false, min: false, max: false },
    monitor: { x: 160, y: 70, w: Math.min(700, w - 240), h: Math.min(540, h - 100), z: 1, open: false, min: false, max: false },
    settings: { x: 200, y: 90, w: 520, h: Math.min(520, h - 120), z: 1, open: false, min: false, max: false },
  }
}

function useClock() {
  const [now, setNow] = useState(() => new Date())
  useEffect(() => {
    const timer = setInterval(() => setNow(new Date()), 15000)
    return () => clearInterval(timer)
  }, [])
  return now
}

function useMediaQuery(query) {
  const [matches, setMatches] = useState(() => window.matchMedia?.(query).matches ?? false)
  useEffect(() => {
    const media = window.matchMedia?.(query)
    if (!media) return undefined
    const update = () => setMatches(media.matches)
    media.addEventListener('change', update)
    return () => media.removeEventListener('change', update)
  }, [query])
  return matches
}

function formatRemaining(ms) {
  const total = Math.max(0, Math.ceil(ms / 1000))
  return `${Math.floor(total / 60)}:${String(total % 60).padStart(2, '0')}`
}

/**
 * Ubuntu GNOME 스타일 가상 데스크톱. 모든 명령은 driver(서버의 가상 셸 엔진)로 전달되며
 * 화면은 서버가 돌려준 가상 상태 스냅숏만 그린다.
 */
export default function Desktop({
  driver, initial, catalog, xpPolicy, mode, onExit, onRetry, onNext, nextStageId, onList, onFatal, timeLimitMs,
}) {
  const [view, setView] = useState(initial.view)
  const [run, setRun] = useState(initial.run)
  const [lines, setLines] = useState(() => {
    const restored = []
    if (initial.view?.output) restored.push(makeLine('out', initial.view.output))
    for (const item of initial.transcript ?? []) {
      restored.push(makeLine('cmd', item.command, {
        prompt: { user: initial.view?.state?.user, host: initial.view?.state?.host, path: initial.view?.state?.prompt_path },
      }))
      if (item.output) restored.push(makeLine('out', item.output))
    }
    if ((initial.transcript ?? []).length) restored.push(makeLine('sys', '— 이전 세션 기록을 복원했습니다 —\n'))
    return restored
  })
  const [busy, setBusy] = useState(false)
  const [result, setResult] = useState(initial.result ?? null)
  const [showResult, setShowResult] = useState(Boolean(initial.result))
  const [settings, setSettings] = useState(loadSettings)
  const [frames, setFrames] = useState(null)
  const [active, setActive] = useState('terminal')
  const [mobileTab, setMobileTab] = useState('terminal')
  const [activities, setActivities] = useState(false)
  const [manualFocus, setManualFocus] = useState(null)
  const [missionCollapsed, setMissionCollapsed] = useState(false)
  const [toasts, setToasts] = useState([])
  const [remaining, setRemaining] = useState(null)
  const [statusMenu, setStatusMenu] = useState(false)
  const areaRef = useRef(null)
  const terminalRef = useRef(null)
  const deadlineRef = useRef(null)
  const expiringRef = useRef(false)
  const zRef = useRef(10)
  const isMobile = useMediaQuery(MOBILE_QUERY)
  const prefersReduced = useMediaQuery('(prefers-reduced-motion: reduce)')
  const now = useClock()

  const state = view?.state
  const mission = view?.mission
  const official = driver.official
  const finished = Boolean(view?.finished)

  // 게임 화면 진입 시 페이지 스크롤을 잠그고, 나갈 때 원래대로 되돌린다.
  useEffect(() => {
    document.body.classList.add('lq-body-lock')
    return () => document.body.classList.remove('lq-body-lock')
  }, [])

  useEffect(() => {
    localStorage.setItem(SETTINGS_KEY, JSON.stringify(settings))
  }, [settings])

  useEffect(() => {
    const el = areaRef.current
    if (!el || frames) return
    setFrames(initialFrames(el.clientWidth, el.clientHeight))
  }, [frames])

  // 창 배치가 끝난 뒤(터미널이 렌더링된 뒤) 포커스와 명령 이력을 복원한다.
  const terminalReady = Boolean(frames) || isMobile
  useEffect(() => {
    if (!terminalReady) return
    terminalRef.current?.focus()
    const history = (initial.transcript ?? []).map((item) => item.command)
    if (history.length) terminalRef.current?.setHistory(history)
  }, [initial, terminalReady])

  const toast = useCallback((text, tone = 'info') => {
    const id = Math.random().toString(36).slice(2)
    setToasts((prev) => prev.concat({ id, text, tone }).slice(-4))
    setTimeout(() => setToasts((prev) => prev.filter((t) => t.id !== id)), 4200)
  }, [])

  // ------------------------------------------------------------ TA timer
  useEffect(() => {
    // 공식 경기는 서버가 알려 준 남은 시간으로 맞추고, 비공식 연습은 브라우저 타이머만 사용한다.
    if (mode !== 'TIME_ATTACK') return
    if (run?.remaining_ms != null) deadlineRef.current = Date.now() + run.remaining_ms
    else if (deadlineRef.current == null && timeLimitMs) deadlineRef.current = Date.now() + timeLimitMs
  }, [mode, run, timeLimitMs])

  const handleResponse = useCallback((res) => {
    if (res.run) setRun(res.run)
    if (res.view) {
      setView(res.view)
      const out = []
      if (res.view.clear) setLines([])
      else if (res.view.output && !res.view.duplicate) out.push(makeLine('out', res.view.output))
      if (res.view.explanation && res.view.exit_code !== 0) out.push(makeLine('explain', `💡 ${res.view.explanation}\n`))
      for (const event of res.view.events ?? []) {
        if (event === 'STAGE_CLEARED') {
          out.push(makeLine('sys', '\n✔ MISSION CLEAR — 모든 완료 조건을 충족했습니다.\n'))
          toast('MISSION CLEAR!', 'success')
        } else if (event === 'NEXT_STAGE') {
          out.push(makeLine('sys', `\n▶ 다음 미션: ${res.view.mission?.stage?.title ?? ''} — 새 환경에 접속했습니다.\n`))
        } else if (event === 'STAGE_SKIPPED') {
          out.push(makeLine('sys', '\n↷ 미션을 건너뛰었습니다.\n'))
        } else if (event === 'RESET') {
          setLines([makeLine('sys', '환경을 초기 상태로 되돌렸습니다.\n'), makeLine('out', res.view.output)])
        } else if (event.startsWith('ACHIEVEMENT:')) {
          toast(`업적 달성: ${event.slice(12).replace('LQ_', '').replaceAll('_', ' ')}`, 'success')
        }
      }
      if (out.length && !(res.view.events ?? []).includes('RESET')) setLines((prev) => prev.concat(out).slice(-1500))
    }
    if ((res.events ?? []).includes('TIME_UP')) {
      setLines((prev) => prev.concat(makeLine('sys', '\n⏰ TIME UP — 제한 시간이 종료되었습니다.\n')))
    }
    if (res.result) {
      setResult(res.result)
      setShowResult(true)
    }
  }, [toast])

  const call = useCallback(async (action, label) => {
    setBusy(true)
    try {
      handleResponse(await action())
    } catch (error) {
      if (error.status === 401) {
        onFatal?.('로그인이 만료되었습니다. 다시 로그인해주세요.')
        return
      }
      const message = error.message || '요청을 처리하지 못했습니다.'
      setLines((prev) => prev.concat(makeLine('error', `[${label}] ${message}\n`)))
      if (error.data?.code === 'RUN_FINISHED' || error.data?.code === 'RUN_NOT_FOUND') toast(message, 'warn')
    } finally {
      setBusy(false)
      requestAnimationFrame(() => terminalRef.current?.focus())
    }
  }, [handleResponse, onFatal, toast])


  const submit = useCallback((text) => call(() => driver.command(text), '명령 실행'), [call, driver])

  const localTimeAttackResult = useCallback((expired) => ({
    mode: 'TIME_ATTACK', official: false, expired, difficulty: initial.difficulty,
    cleared_count: mission?.cleared_count ?? 0, total: mission?.total ?? 0, score: 0, time_bonus: 0,
    command_count: 0, hints_used: 0, duration_ms: null, stages: [], xp: { status: 'UNOFFICIAL' },
  }), [initial.difficulty, mission])

  const finishTimeAttack = useCallback(() => {
    // eslint-disable-next-line no-alert
    if (!window.confirm('타임어택을 지금 종료하고 현재까지의 기록을 확정할까요?')) return
    if (official) call(() => driver.finish(), '타임어택 종료')
    else {
      setResult(localTimeAttackResult(false))
      setShowResult(true)
    }
  }, [official, call, driver, localTimeAttackResult])

  useEffect(() => {
    if (mode !== 'TIME_ATTACK' || finished || result) return undefined
    const timer = setInterval(() => {
      if (deadlineRef.current == null) return
      const left = deadlineRef.current - Date.now()
      setRemaining(left)
      if (left <= 0 && !expiringRef.current) {
        expiringRef.current = true
        if (official) {
          // 마감 판정은 서버가 한다. 서버 시각으로 만료 처리된 결과를 받아 온다.
          call(() => driver.refresh(), '시간 종료')
        } else {
          setResult(localTimeAttackResult(true))
          setShowResult(true)
        }
      }
    }, 250)
    return () => clearInterval(timer)
  }, [mode, finished, result, official, driver, call, localTimeAttackResult])

  // --------------------------------------------------------------- windows
  const focusWindow = useCallback((id) => {
    setActive(id)
    zRef.current += 1
    const z = zRef.current
    setFrames((prev) => (prev && prev[id].z !== z ? { ...prev, [id]: { ...prev[id], z } } : prev))
  }, [])

  const changeWindow = useCallback((id, patch) => {
    setFrames((prev) => ({ ...prev, [id]: { ...prev[id], ...patch } }))
  }, [])

  const openApp = useCallback((id) => {
    setActivities(false)
    if (isMobile) {
      setMobileTab(id)
    } else {
      setFrames((prev) => ({ ...prev, [id]: { ...prev[id], open: true, min: false } }))
      focusWindow(id)
    }
    if (id === 'terminal') requestAnimationFrame(() => terminalRef.current?.focus())
  }, [focusWindow, isMobile])

  const closeWindow = useCallback((id) => {
    setFrames((prev) => ({ ...prev, [id]: { ...prev[id], open: false, max: false } }))
  }, [])

  const openManual = useCallback((name) => {
    setManualFocus(name ?? null)
    openApp('manual')
  }, [openApp])

  useEffect(() => {
    const onKey = (event) => {
      if (event.key === 'Escape') {
        setActivities(false)
        setStatusMenu(false)
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [])

  const exit = () => {
    if (mode === 'TIME_ATTACK' && official && !finished && !result) {
      // eslint-disable-next-line no-alert
      if (!window.confirm('타임어택 시간은 서버에서 계속 흐릅니다. LINUX QUEST 로비로 나갈까요? (이어하기로 돌아올 수 있습니다)')) return
    }
    onExit()
  }

  const commandNames = useMemo(() => (catalog?.manual ?? []).map((m) => m.name), [catalog])
  const prompt = {
    user: state?.user ?? 'player', host: state?.host ?? 'playmate', path: state?.prompt_path ?? '~', cwd: state?.cwd ?? '/home/player',
  }
  const taInfo = mode === 'TIME_ATTACK' && remaining != null
    ? <span>남은 시간 <strong className={remaining < 60000 ? 'lq-hot' : ''}>{formatRemaining(remaining)}</strong></span>
    : null

  const renderApp = (id) => {
    switch (id) {
      case 'terminal':
        return (
          <Terminal
            ref={terminalRef}
            lines={lines}
            onLines={setLines}
            prompt={prompt}
            onSubmit={submit}
            busy={busy}
            commands={commandNames}
            files={state?.files ?? []}
            fontSize={settings.fontSize}
            disabled={(mode === 'TIME_ATTACK' || official) && (finished || Boolean(result))}
          />
        )
      case 'files':
        return <FilesApp state={state} />
      case 'mission':
        return (
          <MissionPanel
            mission={mission}
            mode={mode}
            official={official}
            xpPolicy={xpPolicy}
            busy={busy}
            collapsed={missionCollapsed}
            onToggle={() => setMissionCollapsed((v) => !v)}
            onHint={() => call(() => driver.hint(), '힌트')}
            onReset={() => call(() => driver.reset(), '재시작')}
            onSkip={() => call(() => driver.skip(), '건너뛰기')}
            onFinish={finishTimeAttack}
            onNext={mode === 'STORY' && mission?.cleared && nextStageId ? onNext : null}
            hasResult={Boolean(result)}
            onShowResult={() => setShowResult(true)}
            onOpenManual={openManual}
            timeAttack={taInfo}
          />
        )
      case 'manual':
        return <ManualApp manual={catalog?.manual ?? []} focus={manualFocus} />
      case 'monitor':
        return <MonitorApp state={state} />
      case 'settings':
        return <SettingsApp settings={settings} onChange={(patch) => setSettings((s) => ({ ...s, ...patch }))} official={official} mode={mode} />
      default:
        return null
    }
  }

  const reduce = settings.reduceMotion || prefersReduced
  const activeTitle = APPS.find((a) => a.id === (isMobile ? mobileTab : active))?.title ?? 'Terminal'
  const modeLabel = { STORY: 'STORY', TIME_ATTACK: 'TIME ATTACK', PRACTICE: 'FREE PRACTICE' }[mode]

  // 전체 화면 가상 데스크톱은 공통 게임 페이지(.pq-panel) 밖 document.body 에 렌더링한다.
  // 공통 레이아웃의 button 스타일·overflow·쌓임 맥락이 게임 창에 영향을 주지 않게 하기 위함이다.
  return createPortal(
    <div className={`lq-desktop theme-${settings.theme}${reduce ? ' lq-reduce-motion' : ''}${isMobile ? ' is-mobile' : ''}`}>
      <header className="lq-topbar">
        <button type="button" className="lq-activities" onClick={() => setActivities((v) => !v)} aria-expanded={activities}>
          Activities
        </button>
        <span className="lq-topbar-app">{activeTitle}</span>
        <time className="lq-topbar-clock" dateTime={now.toISOString()}>
          {now.toLocaleDateString('ko-KR', { month: 'short', day: 'numeric', weekday: 'short' })}{' '}
          {now.toLocaleTimeString('ko-KR', { hour: '2-digit', minute: '2-digit' })}
        </time>
        <div className="lq-topbar-status">
          <span className={`lq-chip ${official ? 'is-official' : 'is-unofficial'}`}>{official ? 'OFFICIAL' : '비공식'}</span>
          <span className="lq-chip">{modeLabel}</span>
          {taInfo && <span className="lq-topbar-timer" role="timer" aria-live="off">{taInfo}</span>}
          <button type="button" className="lq-status-btn" onClick={() => setStatusMenu((v) => !v)} aria-expanded={statusMenu} aria-label="시스템 상태 메뉴">
            <Icon name="network" size={16} />
            <span className="lq-sim-tag">SIM</span>
            <Icon name="power" size={16} />
          </button>
          {statusMenu && (
            <div className="lq-status-menu" role="menu">
              <p><Icon name="network" size={14} /> 가상 네트워크: playmate-vlan (시뮬레이션)</p>
              <p><Icon name="monitor" size={14} /> CPU {state?.system?.cpu_percent ?? 0}% · 디스크 {state?.system?.disk_percent ?? 0}% (가상)</p>
              <p className="lq-dim">실제 기기·네트워크 정보가 아닙니다.</p>
              <button type="button" role="menuitem" onClick={() => { setStatusMenu(false); openApp('settings') }}>설정</button>
              <button type="button" role="menuitem" onClick={exit}>로비로 나가기</button>
            </div>
          )}
        </div>
      </header>

      <div className="lq-workspace">
        <nav className="lq-dock" aria-label="애플리케이션 Dock">
          {APPS.map((app) => {
            const frame = frames?.[app.id]
            const running = isMobile ? mobileTab === app.id : frame?.open
            return (
              <button
                key={app.id}
                type="button"
                className={`lq-dock-item${running ? ' is-running' : ''}${(isMobile ? mobileTab : active) === app.id ? ' is-active' : ''}`}
                onClick={() => openApp(app.id)}
                aria-label={app.title}
                title={app.title}
              >
                <Icon name={app.icon} size={24} />
                <span className="lq-dock-label">{app.label}</span>
              </button>
            )
          })}
          <span className="lq-dock-sep" aria-hidden="true" />
          <button type="button" className="lq-dock-item is-exit" onClick={exit} aria-label="LINUX QUEST 로비로 돌아가기" title="LINUX QUEST 로비로 돌아가기">
            <Icon name="exit" size={24} />
            <span className="lq-dock-label">나가기</span>
          </button>
        </nav>

        <main className="lq-area" ref={areaRef}>
          {isMobile ? (
            <div className="lq-mobile-panel" aria-label={activeTitle}>
              {mobileTab !== 'terminal' && mission?.stage && (
                <div className="lq-mobile-mission-strip">
                  {mission.stage.title} · {mission.objectives.filter((o) => o.done).length}/{mission.objectives.length}
                </div>
              )}
              <div className={`lq-mobile-body is-${mobileTab}`}>{renderApp(mobileTab)}</div>
            </div>
          ) : frames && APPS.map((app) => (
            <Window
              key={app.id}
              id={app.id}
              title={app.id === 'terminal' ? `${prompt.user}@${prompt.host}: ${prompt.path}` : app.title}
              icon={app.icon}
              frame={frames[app.id]}
              active={active === app.id}
              onFocus={focusWindow}
              onChange={changeWindow}
              onClose={closeWindow}
              bounds={{ width: areaRef.current?.clientWidth, height: areaRef.current?.clientHeight }}
            >
              {renderApp(app.id)}
            </Window>
          ))}

          {activities && (
            <div className="lq-overview" role="dialog" aria-label="Activities">
              <h2>Activities</h2>
              <div className="lq-overview-grid">
                {APPS.map((app) => (
                  <button key={app.id} type="button" onClick={() => openApp(app.id)}>
                    <Icon name={app.icon} size={36} />
                    <span>{app.title}</span>
                  </button>
                ))}
                <button type="button" onClick={exit}>
                  <Icon name="exit" size={36} />
                  <span>로비로</span>
                </button>
              </div>
              <p className="lq-dim">Esc 로 닫기 · 이 데스크톱은 학습용 가상 환경입니다.</p>
            </div>
          )}

          <div className="lq-toasts" aria-live="polite">
            {toasts.map((t) => <div key={t.id} className={`lq-toast is-${t.tone}`}>{t.text}</div>)}
          </div>
        </main>
      </div>

      {isMobile && (
        <nav className="lq-mobile-tabs" aria-label="화면 전환">
          {APPS.filter((a) => a.id !== 'settings').map((app) => (
            <button key={app.id} type="button" className={mobileTab === app.id ? 'is-active' : ''} onClick={() => openApp(app.id)} aria-current={mobileTab === app.id ? 'page' : undefined}>
              <Icon name={app.icon} size={20} />
              <span>{app.label}</span>
            </button>
          ))}
        </nav>
      )}

      {showResult && result && (
        <ResultScreen
          result={result}
          onRetry={onRetry}
          onNext={nextStageId && result.mode === 'STORY' ? onNext : null}
          onList={onList}
          onClose={() => setShowResult(false)}
        />
      )}
    </div>,
    document.body,
  )
}
