import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useLocation, useNavigate } from 'react-router-dom'

import Desktop from './Desktop'
import { createLocalDriver, createOfficialDriver } from './driver'
import { linuxQuestApi } from './linuxQuestApi'
import Lobby from './Lobby'
import './linux-quest.css'

// 공통 게임 페이지(/growth/game/linux) 안에서 로비와 플레이 화면을 ?play=1 로만 구분한다.
// growthNavigation 은 경로만 보므로 공통 라우팅을 바꾸지 않고 뒤로 가기·새로고침 복원이 동작한다.
export const LOBBY_PATH = '/growth/game/linux'
export const PLAY_PATH = `${LOBBY_PATH}?play=1`
export const isPlayLocation = (location) => new URLSearchParams(location.search).get('play') === '1'
const ACTIVE_KEY = 'linux-quest-active'
const FALLBACK_CODES = new Set(['OFFICIAL_UNAVAILABLE', 'NO_COHORT'])

function readActive() {
  try {
    const value = JSON.parse(sessionStorage.getItem(ACTIVE_KEY) || 'null')
    return value && typeof value === 'object' ? value : null
  } catch {
    return null
  }
}

function saveActive(value) {
  if (value) sessionStorage.setItem(ACTIVE_KEY, JSON.stringify(value))
  else sessionStorage.removeItem(ACTIVE_KEY)
}

/** 로컬(비공식) 드라이버의 입력 로그를 새로고침 복원용으로 sessionStorage 에 보관한다. */
function persisting(driver, target) {
  const wrap = (fn) => async (...args) => {
    const res = await fn(...args)
    saveActive({ kind: 'local', ...target, history: driver.history() })
    return res
  }
  return { ...driver, command: wrap(driver.command), hint: wrap(driver.hint), reset: wrap(driver.reset), skip: wrap(driver.skip) }
}

export default function LinuxQuestApp({ onUnauthorized }) {
  const location = useLocation()
  const navigate = useNavigate()
  const [catalog, setCatalog] = useState(null)
  const [progress, setProgress] = useState(null)
  const [error, setError] = useState('')
  const [session, setSession] = useState(null)
  const [starting, setStarting] = useState(false)
  const [fallback, setFallback] = useState(null)
  const [notice, setNotice] = useState('')
  const inPlay = isPlayLocation(location)

  const loadProgress = useCallback(async () => {
    try {
      setProgress(await linuxQuestApi.progress())
    } catch (err) {
      if (err.status === 401) onUnauthorized?.()
      setProgress({ official: false, stages: [], time_attack: [], achievements: [], xp_policy: {} })
    }
  }, [onUnauthorized])

  useEffect(() => {
    const controller = new AbortController()
    linuxQuestApi.catalog(controller.signal)
      .then(setCatalog)
      .catch((err) => {
        if (err.name === 'AbortError') return
        if (err.status === 401) onUnauthorized?.()
        setError(err.message || 'LINUX QUEST 정보를 불러오지 못했습니다.')
      })
    loadProgress()
    return () => controller.abort()
  }, [loadProgress, onUnauthorized])

  const stageOrder = useMemo(() => (catalog?.difficulties ?? []).flatMap((d) => d.stages.map((s) => s.id)), [catalog])
  const nextOf = useCallback((stageId) => {
    const index = stageOrder.indexOf(stageId)
    return index >= 0 && index < stageOrder.length - 1 ? stageOrder[index + 1] : null
  }, [stageOrder])

  const enter = useCallback((next) => {
    setSession({ ...next, key: Date.now() })
    if (!isPlayLocation(location)) navigate(PLAY_PATH)
  }, [location, navigate])

  const startLocal = useCallback(async (target, history = []) => {
    const driver = persisting(createLocalDriver(linuxQuestApi, target, history), target)
    const res = await driver.start()
    saveActive({ kind: 'local', ...target, history: driver.history() })
    enter({ driver, target, initial: { view: res.view, run: null, transcript: [], difficulty: target.difficulty } })
  }, [enter])

  const startOfficial = useCallback(async (target) => {
    const res = await linuxQuestApi.startRun(target)
    saveActive({ kind: 'official', runId: res.run.run_id, ...target })
    enter({ driver: createOfficialDriver(linuxQuestApi, res.run), target, initial: { ...res, difficulty: target.difficulty } })
  }, [enter])

  const start = useCallback(async (target) => {
    setStarting(true)
    setNotice('')
    try {
      const officialPossible = progress?.official && progress?.can_play_official
      if (target.mode === 'PRACTICE') await startLocal(target)
      else if (!officialPossible) setFallback({ target, message: progress?.reason === 'NO_COHORT'
        ? '기수 등록이 확인된 회원만 공식 기록을 남길 수 있습니다.'
        : '공식 기록 저장소가 준비되지 않았습니다.' })
      else await startOfficial(target)
    } catch (err) {
      if (err.status === 401) onUnauthorized?.()
      else if (FALLBACK_CODES.has(err.data?.code)) setFallback({ target, message: err.message })
      else setNotice(err.message || '게임을 시작하지 못했습니다.')
    } finally {
      setStarting(false)
    }
  }, [progress, startLocal, startOfficial, onUnauthorized])

  const resumeTarget = useMemo(() => {
    if (progress?.running) {
      return { kind: 'official', runId: progress.running.match_id, mode: progress.running.play_mode, difficulty: progress.running.difficulty, stageId: progress.running.stage_id }
    }
    const saved = readActive()
    return saved?.kind === 'local' ? saved : null
  }, [progress])

  const resume = useCallback(async (target = resumeTarget) => {
    if (!target) return
    setStarting(true)
    try {
      if (target.kind === 'official') {
        const res = await linuxQuestApi.getRun(target.runId)
        const run = res.run
        saveActive({ kind: 'official', runId: run.run_id, mode: run.mode, difficulty: run.difficulty, stageId: run.stage_id })
        enter({
          driver: createOfficialDriver(linuxQuestApi, run),
          target: { mode: run.mode, difficulty: run.difficulty, stageId: run.stage_id },
          initial: { ...res, difficulty: run.difficulty },
        })
      } else {
        const { mode, difficulty = null, stageId = null, history = [] } = target
        await startLocal({ mode, difficulty, stageId }, history)
      }
    } catch (err) {
      if (err.status === 401) onUnauthorized?.()
      saveActive(null)
      setNotice(err.message || '이전 게임을 복원하지 못했습니다.')
      if (isPlayLocation(location)) navigate(LOBBY_PATH, { replace: true })
    } finally {
      setStarting(false)
    }
  }, [resumeTarget, enter, startLocal, onUnauthorized, location, navigate])

  // 새로고침이나 주소 직접 입력으로 play 화면에 들어오면 마지막 게임을 복원한다.
  useEffect(() => {
    if (!inPlay || session || !catalog || !progress || starting) return
    const saved = readActive()
    if (saved?.kind === 'official') resume({ kind: 'official', runId: saved.runId })
    else if (saved?.kind === 'local') resume(saved)
    else navigate(LOBBY_PATH, { replace: true })
  }, [inPlay, session, catalog, progress, starting, resume, navigate])

  // 뒤로 가기 등으로 play 화면을 벗어나면 데스크톱을 정리한다(경기는 서버에 남아 이어하기 가능).
  const wasInPlay = useRef(inPlay)
  useEffect(() => {
    if (wasInPlay.current && !inPlay) {
      setSession(null)
      loadProgress()
    }
    wasInPlay.current = inPlay
  }, [inPlay, loadProgress])

  const leave = useCallback(() => {
    navigate(LOBBY_PATH)
  }, [navigate])

  const leaveFinished = useCallback(() => {
    saveActive(null)
    navigate(LOBBY_PATH)
  }, [navigate])

  if (error) {
    return (
      <div className="lq-shell-error" role="alert">
        <h1>LINUX QUEST</h1>
        <p>{error}</p>
        <button type="button" className="lq-btn" onClick={() => window.location.reload()}>다시 시도</button>
      </div>
    )
  }
  if (!catalog || !progress) {
    return <div className="lq-loading" role="status"><span className="lq-pulse" />서버에 접속하는 중…</div>
  }

  if (inPlay && session) {
    const { driver, target, initial } = session
    const next = target.mode === 'STORY' ? nextOf(target.stageId) : null
    return (
      <Desktop
        key={session.key}
        driver={driver}
        initial={initial}
        catalog={catalog}
        xpPolicy={progress.xp_policy}
        mode={target.mode}
        timeLimitMs={target.mode === 'TIME_ATTACK'
          ? catalog.difficulties.find((d) => d.key === target.difficulty)?.time_attack.seconds * 1000
          : null}
        nextStageId={next}
        onNext={() => (driver.official ? start : (t) => startLocal(t))({ mode: 'STORY', difficulty: next?.split('-')[0].toUpperCase(), stageId: next })}
        onRetry={() => (driver.official ? start : (t) => startLocal(t))(target)}
        onList={leaveFinished}
        onExit={leave}
        onFatal={() => onUnauthorized?.()}
      />
    )
  }
  if (inPlay) {
    return <div className="lq-loading" role="status"><span className="lq-pulse" />이전 세션을 복원하는 중…</div>
  }

  const resumeLabel = resumeTarget
    ? `${resumeTarget.kind === 'official' ? '' : '비공식 · '}${resumeTarget.mode === 'STORY' ? resumeTarget.stageId : resumeTarget.mode === 'PRACTICE' ? '자유 실습' : `${resumeTarget.difficulty} 타임어택`}`
    : ''

  return (
    <div className="lq-root">
      <Lobby
        catalog={catalog}
        progress={progress}
        onStart={start}
        onResume={() => resume()}
        resumeLabel={resumeLabel}
        starting={starting}
        notice={notice}
      />
      {fallback && (
        <div className="lq-result-backdrop" role="presentation">
          <section className="lq-dialog" role="dialog" aria-modal="true" aria-labelledby="lq-fallback-title">
            <h2 id="lq-fallback-title">비공식 연습 모드로 플레이할까요?</h2>
            <p>{fallback.message}</p>
            <p className="lq-dim">비공식 모드에서도 같은 미션과 가상 환경을 그대로 플레이할 수 있지만, 점수·XP·랭킹·업적은 저장되지 않습니다.</p>
            <div className="lq-result-actions">
              <button type="button" className="lq-btn ghost" onClick={() => setFallback(null)}>취소</button>
              <button
                type="button"
                className="lq-btn primary"
                onClick={async () => {
                  const { target } = fallback
                  setFallback(null)
                  setStarting(true)
                  try { await startLocal(target) } catch (err) { setNotice(err.message) } finally { setStarting(false) }
                }}
              >
                비공식으로 시작
              </button>
            </div>
          </section>
        </div>
      )}
    </div>
  )
}
