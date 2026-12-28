import {
  useCallback,
  useEffect,
  useRef,
  useState,
} from 'react'

import BattleMain from './components/BattleMain'
import LiveCodingBattle from './LiveCodingBattle'
import { BATTLE_MODE } from './runtime/battleConfig.js'
import MatchingRoom from './components/MatchingRoom'
import WaitingRoom from './components/WaitingRoom'
import BattleCountdown from './components/BattleCountdown'
import BattleArena from './components/BattleArena'
import BattleResult from './components/BattleResult'
import RuntimeReadiness from './components/RuntimeReadiness'
import {
  getDifficulty,
  COUNTDOWN_SECONDS,
} from './utils/battleRules'

const IS_DEV = import.meta.env.DEV

const MOCK_MATCH_DELAY = 2000
const MOCK_READY_DELAY = 1000

const INITIAL_RUNTIME = Object.freeze({
  editor: 'loading',
  python: 'loading',
  runner: 'loading',
})

const SCREENS = Object.freeze({
  MAIN: 'main',
  MATCHING: 'matching',
  WAITING: 'waiting',
  COUNTDOWN: 'countdown',
  PLAYING: 'playing',
  RESULT: 'result',
})

const INITIAL_STATS = Object.freeze({
  wins: 0,
  losses: 0,
  draws: 0,
})

function DemoCodingBattle() {
  const [difficulty, setDifficulty] = useState('easy')
  const [screen, setScreen] = useState(SCREENS.MAIN)

  const [ready, setReady] = useState(false)
  const [opponentReady, setOpponentReady] = useState(false)

  const [countdownEndsAt, setCountdownEndsAt] = useState(null)
  const [battleEndsAt, setBattleEndsAt] = useState(null)

  const [result, setResult] = useState(null)
  const [stats, setStats] = useState(INITIAL_STATS)

  const [runtime, setRuntime] = useState(
    INITIAL_RUNTIME,
  )

  const runtimeReady = Object.values(runtime).every(
    status => status === 'ready',
  )

  // 경기 결과 중복 확정 방지
  const finalizedRef = useRef(false)

  // 1. 난이도 선택
  function handleDifficultyChange(id) {
    if (screen !== SCREENS.MAIN) return

    if (getDifficulty(id)) {
      setDifficulty(id)
    }
  }

  // 2. 게임 상태 초기화
  // 누적 전적은 초기화하지 않음
  function clearBattleState() {
    setReady(false)
    setOpponentReady(false)

    setCountdownEndsAt(null)
    setBattleEndsAt(null)

    setResult(null)
    setRuntime(INITIAL_RUNTIME)

    finalizedRef.current = false
  }

  function resetBattle() {
    clearBattleState()
    setScreen(SCREENS.MAIN)
  }

  // 3. 대결 시작 및 다시 대결
  function startMatching() {
    if (!IS_DEV) return
    if (!getDifficulty(difficulty)) return

    if (
      screen !== SCREENS.MAIN &&
      screen !== SCREENS.RESULT
    ) {
      return
    }

    clearBattleState()
    setScreen(SCREENS.MATCHING)
  }

  // 4. 준비 상태 변경
  function handleReady(nextReady) {
    if (screen !== SCREENS.WAITING) return
    if (typeof nextReady !== 'boolean') return
    if (ready && opponentReady) return

    if (nextReady && !runtimeReady) return

    setReady(nextReady)
  }
  // 5. 개발용 자동 매칭
  useEffect(() => {
    if (!IS_DEV || screen !== SCREENS.MATCHING) {
      return
    }

    const timer = window.setTimeout(() => {
      setScreen(current =>
        current === SCREENS.MATCHING
          ? SCREENS.WAITING
          : current,
      )
    }, MOCK_MATCH_DELAY)

    return () => window.clearTimeout(timer)
  }, [screen])


  // 6. 상대방 자동 준비 및 카운트다운
  useEffect(() => {
    if (
      !IS_DEV ||
      screen !== SCREENS.WAITING ||
      !runtimeReady ||
      !ready ||
      opponentReady
    ) {
      return
    }

    const selected = getDifficulty(difficulty)

    if (!selected) return

    const timer = window.setTimeout(() => {
      const startAt =
        Date.now() + COUNTDOWN_SECONDS * 1000

      setOpponentReady(true)
      setCountdownEndsAt(startAt)

      setBattleEndsAt(
        startAt + selected.durationSeconds * 1000,
      )

      setScreen(SCREENS.COUNTDOWN)
    }, MOCK_READY_DELAY)

    return () => window.clearTimeout(timer)
  }, [
    screen,
    ready,
    opponentReady,
    difficulty,
    runtimeReady,
  ])

  // 7. 카운트다운 종료
  useEffect(() => {
    if (
      !IS_DEV ||
      screen !== SCREENS.COUNTDOWN ||
      !countdownEndsAt
    ) {
      return
    }

    const delay = Math.max(
      0,
      countdownEndsAt - Date.now(),
    )

    const timer = window.setTimeout(() => {
      setScreen(current =>
        current === SCREENS.COUNTDOWN
          ? SCREENS.PLAYING
          : current,
      )
    }, delay)

    return () => window.clearTimeout(timer)
  }, [screen, countdownEndsAt])

  // 8. 경기 결과 확정
  // 백엔드 연동 전에는 중도 포기와 시간 종료만 처리
  const finishBattle = useCallback(({
    reason,
    code = '',
    usedAttempts = 0,
  }) => {
    if (!IS_DEV) return
    if (screen !== SCREENS.PLAYING) return
    if (finalizedRef.current) return

    if (
      reason !== 'forfeit' &&
      reason !== 'timeout' &&
      reason !== 'accepted'
    ) {
      return
    }

    const selected = getDifficulty(difficulty)

    if (!selected || !battleEndsAt) return

    const now = Date.now()

    // 서버 연동 전 임시 종료 정책
    if (reason === 'timeout' && now < battleEndsAt) {
      return
    }

    const finalReason = now >= battleEndsAt
      ? 'timeout'
      : reason

    const outcome = finalReason === 'accepted'
      ? 'win'
      : finalReason === 'forfeit'
        ? 'loss'
        : 'draw'

    const startedAt =
      battleEndsAt - selected.durationSeconds * 1000

    const elapsedSeconds = Math.min(
      selected.durationSeconds,
      Math.max(
        0,
        Math.floor((now - startedAt) / 1000),
      ),
    )

    finalizedRef.current = true

    setResult({
      outcome,
      reason: finalReason,
      elapsedSeconds,
      usedAttempts: Math.max(
        0,
        Math.min(3, usedAttempts),
      ),
      code,
      opponentCode: null,
    })

    // 동일 경기 전적 중복 집계 방지
    setStats(previous => ({
      wins:
        previous.wins + (outcome === 'win' ? 1 : 0),
      losses:
        previous.losses + (outcome === 'loss' ? 1 : 0),
      draws:
        previous.draws + (outcome === 'draw' ? 1 : 0),
    }))

    setScreen(SCREENS.RESULT)
  }, [screen, difficulty, battleEndsAt])

  // 9. 화면 변경 시 스크롤 초기화
  useEffect(() => {
    window.scrollTo({
      top: 0,
      behavior: 'auto',
    })
  }, [screen])

  // 10. 게임 상태별 화면
  switch (screen) {
    case SCREENS.MATCHING:
      return (
        <MatchingRoom
          difficulty={difficulty}
          onCancel={resetBattle}
        />
      )

    case SCREENS.WAITING:
      return (
        <>
          <RuntimeReadiness
            onRuntimeChange={setRuntime}
          />

          <WaitingRoom
            difficulty={difficulty}
            player={{
              nickname: '나',
              ready,
            }}
            opponent={{
              nickname: '테스트 상대방',
              ready: opponentReady,
            }}
            runtime={runtime}
            onReady={handleReady}
            onCancel={resetBattle}
          />
        </>
      )

    case SCREENS.COUNTDOWN:
      return (
        <BattleCountdown
          difficulty={difficulty}
          endsAt={countdownEndsAt}
        />
      )

    case SCREENS.PLAYING:
      return (
        <BattleArena
          difficulty={difficulty}
          endsAt={battleEndsAt}
          onFinish={finishBattle}
        />
      )

    case SCREENS.RESULT:
      return (
        <BattleResult
          difficulty={difficulty}
          result={result}
          stats={stats}
          onRematch={startMatching}
          onHome={resetBattle}
        />
      )

    case SCREENS.MAIN:
    default:
      return (
        <BattleMain
          difficulty={difficulty}
          onDifficultyChange={handleDifficultyChange}
          onStart={IS_DEV ? startMatching : undefined}
        />
      )
  }
}

export default function CodingBattle() {
  const liveEnabled = BATTLE_MODE === 'live'

  return liveEnabled
    ? <LiveCodingBattle />
    : <DemoCodingBattle />
}
