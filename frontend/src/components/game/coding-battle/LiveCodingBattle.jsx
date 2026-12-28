import { useEffect, useRef, useState } from 'react'

import BattleMain from './components/BattleMain'
import MatchingRoom from './components/MatchingRoom'
import WaitingRoom from './components/WaitingRoom'
import RuntimeReadiness from './components/RuntimeReadiness'
import BattleCountdown from './components/BattleCountdown'
import BattleArena from './components/BattleArena'
import {
  removeDraft,
  clearDraftsOnLogout,
} from './runtime/liveBattleDraft'

import {
  AUTH_EXPIRED_EVENT,
  POLL_BACKOFF_MS,
  isBattleRateLimited,
} from './runtime/liveBattleSession'

import {
  rememberMatch,
  forgetMatch,
  recoverRememberedLobby,
} from './runtime/liveBattleResume'
import { removeSavedSubmission } from './runtime/liveSubmissionRecovery'
import LiveBattleResult from './components/LiveBattleResult'

import {
  isTerminalLobby,
  selectMatchId,
} from './runtime/liveBattleResult'

import {
  battleApi,
  getBattleSocketUrl,
} from './runtime/liveBattleApi'

import {
  toLocalTime,
  mapLiveProblem,
} from './runtime/liveBattleState'

import {
  HEARTBEAT_INTERVAL_MS,
  reconnectDelay,
  shouldReconnect,
} from './runtime/liveBattleReconnect'

const INITIAL_RUNTIME = {
  editor: 'loading',
  python: 'loading',
  runner: 'loading',
}

const INITIAL_STATE = {
  queue: { state: 'idle' },
  lobby: null,
  problem: null,
  startsAt: null,
  endsAt: null,
}

const noop = () => {}

export default function LiveCodingBattle() {
  const [difficulty, setDifficulty] = useState('easy')
  const [state, setState] = useState(INITIAL_STATE)
  const [runtime, setRuntime] = useState(INITIAL_RUNTIME)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [connected, setConnected] = useState(false)
  const [connectionStopped, setConnectionStopped] = useState('')

  const actionRef = useRef(null)
  const refreshRef = useRef(null)

  useEffect(() => {
    const controller = new AbortController()
    const { signal } = controller

    let disposed = false
    let stopped = false
    let reconnectAttempt = 0
    let pollRetryAt = 0
    let socket = null
    let reconnectTimer = null
    let heartbeatTimer = null
    let pending = 0
    let chain = Promise.resolve()
    let latest = INITIAL_STATE

    function publish(next) {
      if (disposed || stopped) return

      latest = next
      setState(next)
    }

    function onAuthExpired() {
      if (disposed) return

      stopped = true

      controller.abort()

      window.clearInterval(heartbeatTimer)
      window.clearTimeout(reconnectTimer)

      socket?.close()

      actionRef.current = null
      refreshRef.current = null

      // 이전 회원의 코드와 경기 복구 정보 정리.
      // 언마운트 과정에서 다시 저장되는 것도 차단한다.
      clearDraftsOnLogout()

      latest = INITIAL_STATE

      setState(INITIAL_STATE)
      setBusy(false)
      setConnected(false)
      setError('')

      setConnectionStopped(
        '로그인 세션이 만료되었습니다. 다시 로그인해 주세요.',
      )
    }

    async function refresh(reconcile = false) {
      let queue = await battleApi.status(signal)

      if (
        reconcile &&
        ['waiting', 'reserved'].includes(queue.state)
      ) {
        queue = await battleApi.reconcile(signal)

        if (queue.state === 'rejected') {
          setError('매칭을 완료하지 못했습니다. 다시 신청해 주세요.')
        }
      }

      const previous = latest.lobby

      const matchId = selectMatchId(queue, previous)

      let lobby = null

      if (matchId) {
        // 확정 결과는 불변이므로 반복 조회하지 않는다.
        lobby =
          previous?.match_id === matchId &&
          isTerminalLobby(previous)
            ? previous
            : await battleApi.lobby(matchId, signal)

      } else if (queue.state === 'idle') {
        // 활성 경기나 신규 매칭이 없는 경우에만
        // 이전 경기 복구를 시도한다.
        lobby = await recoverRememberedLobby({
          api: battleApi,
          signal,
        })
      }

      if (disposed || stopped || signal.aborted) return

      if (lobby) {
        rememberMatch(lobby)
      }

      const sameMatch =
        lobby?.match_id === previous?.match_id

      const problem = lobby?.problem
        ? mapLiveProblem(lobby.problem)
        : sameMatch
          ? latest.problem
          : null

      const receivedAt = Date.now()

      if (!disposed) {
        publish({
          queue,
          lobby,
          problem,
          startsAt: lobby?.started_at
            ? toLocalTime(
                lobby.started_at,
                lobby.server_now,
                receivedAt,
              )
            : null,
          endsAt: lobby?.deadline_at
            ? toLocalTime(
                lobby.deadline_at,
                lobby.server_now,
                receivedAt,
              )
            : null,
        })
      }
    }

    // 상태 변경 요청과 조회를 순차 처리해 오래된 응답의 덮어쓰기를 방지한다.
    function enqueue(task, interactive = false) {
      if (disposed || stopped) return

      if (
        !interactive &&
        (pending > 0 || Date.now() < pollRetryAt)
      ) return

      pending += 1

      if (interactive) {
        setBusy(true)
        setError('')
      }

      chain = chain.then(async () => {
        if (disposed || stopped) return

        await task()
      }).catch(err => {
        if (disposed || stopped || err.name === 'AbortError') {
          return
        }

        if (isBattleRateLimited(err)) {
          pollRetryAt = Date.now() + POLL_BACKOFF_MS

          setError(
            '요청이 많아 잠시 후 경기 상태를 다시 확인합니다.',
          )
        } else {
          setError(
            err.message || '서버 연결에 실패했습니다.',
          )
        }
      }).finally(() => {
        pending -= 1
        if (!disposed && interactive) setBusy(false)
      })
    }

    refreshRef.current = () =>
      enqueue(() => refresh())

    actionRef.current = (operation, value) =>
      enqueue(async () => {
        let result

        try {
          switch (operation) {
            case 'join':
              result = await battleApi.join(value, signal)

              if (['waiting', 'reserved', 'matched']
                .includes(result?.state)) {
                forgetMatch()
                publish(INITIAL_STATE)
              }
              break

            case 'home':
              if (isTerminalLobby(latest.lobby)) {
                forgetMatch()
                publish(INITIAL_STATE)
              }
              break

            case 'forfeit':
              result = await battleApi.forfeit(value, signal)
              break
            case 'ready':
              result = await battleApi.ready(value, signal)
              break
            case 'cancelQueue':
              result = await battleApi.cancelQueue(value, signal)
              break
            case 'cancelMatch':
              result = await battleApi.cancelMatch(value, signal)
              break
            default:
              return
          }

          if (result?.state === 'rejected') {
            setError('매칭을 완료하지 못했습니다. 다시 신청해 주세요.')
          }

        } finally {
          await refresh()
        }
      }, true)

    function connect() {
      if (disposed || stopped || socket) return

      const current = new WebSocket(getBattleSocketUrl())
      socket = current

      current.onopen = () => {
        if (disposed || stopped || socket !== current) return

        setConnected(true)

        current.send(JSON.stringify({
          type: 'session.resume',
        }))

        heartbeatTimer = window.setInterval(() => {
          if (current.readyState === WebSocket.OPEN) {
            current.send(JSON.stringify({ type: 'ping' }))
          }
        }, HEARTBEAT_INTERVAL_MS)

        enqueue(() => refresh())
      }

      current.onmessage = event => {
        if (disposed || stopped || socket !== current) return

        try {
          const message = JSON.parse(event.data)

          if (message.type === 'pong') {
            // 연결이 안정적으로 유지됐을 때만 backoff 초기화.
            reconnectAttempt = 0
          } else {
            enqueue(() => refresh())
          }
        } catch {
          // 잘못된 메시지는 사용하지 않는다.
        }
      }

      current.onclose = event => {
        if (socket !== current) return

        socket = null

        window.clearInterval(heartbeatTimer)

        if (disposed || stopped) return

        setConnected(false)

        if (event.code === 4003) {
          onAuthExpired()
          return
        }

        if (!shouldReconnect(event.code)) {
          stopped = true
          controller.abort()

          setConnectionStopped(
            event.code === 4001
              ? '다른 탭에서 코딩 배틀에 접속했습니다.'
              : '인증 또는 연결 정책을 확인해 주세요.',
          )

          return
        }

        const delay = reconnectDelay(reconnectAttempt)

        reconnectAttempt = Math.min(
          reconnectAttempt + 1,
          4,
        )

        reconnectTimer = window.setTimeout(
          connect,
          delay,
        )
      }

      current.onerror = () => {
        if (socket === current) current.close()
      }
    }

    window.addEventListener(
      AUTH_EXPIRED_EVENT,
      onAuthExpired,
    )

    enqueue(() => refresh())
    connect()

    // Pub/Sub 유실, 예약 복구, 카운트다운 종료를 보완한다.
    const timer = window.setInterval(() => {
      enqueue(() => refresh(true))
    }, 2000)

    return () => {
      disposed = true

      window.removeEventListener(
        AUTH_EXPIRED_EVENT,
        onAuthExpired,
      )

      actionRef.current = null
      refreshRef.current = null

      controller.abort()

      window.clearInterval(timer)
      window.clearInterval(heartbeatTimer)
      window.clearTimeout(reconnectTimer)

      socket?.close()
    }
  }, [])

  const { queue, lobby, problem, startsAt, endsAt } = state

  const selected =
    lobby?.difficulty || queue.difficulty || difficulty

  const me = lobby?.players?.find(player => player.is_me)
  const opponent = lobby?.players?.find(player => !player.is_me)

  const terminalMatchId = isTerminalLobby(lobby)
    ? lobby.match_id
    : null

  const memberId = me?.member_id

  useEffect(() => {
    if (terminalMatchId && memberId) {
      removeDraft(memberId, terminalMatchId)
      removeSavedSubmission(memberId, terminalMatchId)
    }
  }, [terminalMatchId, memberId])

  const profile = player => ({
    nickname: player?.nickname,
    avatarUrl: player?.profile_image_url,
    ready: player?.ready,
  })

  const runtimeReady = Object.values(runtime).every(
    status => status === 'ready',
  )

  const act = (operation, value) =>
    actionRef.current?.(operation, value)

  if (connectionStopped) {
    return (
      <section style={{ textAlign: 'center', padding: 24 }}>
        <p role="alert">{connectionStopped}</p>
        <p>계속하려면 로그인 상태를 확인하거나 새로고침해 주세요.</p>
        <button
          type="button"
          onClick={() => window.location.reload()}
        >
          다시 연결하기
        </button>
      </section>
    )
  }

  let content

  if (isTerminalLobby(lobby)) {
    content = (
      <LiveBattleResult
        key={lobby.match_id}
        matchId={lobby.match_id}
        busy={busy}
        onHome={() => {
          if (!busy) act('home')
        }}
        onRematch={() => {
          if (busy) return

          setDifficulty(selected)
          setRuntime(INITIAL_RUNTIME)
          act('join', selected)
        }}
      />
    )
  } else if (lobby?.state === 'waiting') {
    content = (
      <>
        <RuntimeReadiness
          key={lobby.match_id}
          onRuntimeChange={setRuntime}
        />

        <WaitingRoom
          difficulty={selected}
          player={profile(me)}
          opponent={profile(opponent)}
          runtime={runtime}
          readyLocked
          busy={busy}
          onReady={next => {
            if (next && runtimeReady && !busy) {
              act('ready', lobby.match_id)
            }
          }}
          onCancel={() => {
            if (!busy) act('cancelMatch', lobby.match_id)
          }}
        />
      </>
    )
  } else if (lobby?.state === 'countdown') {
    content = (
      <BattleCountdown
        difficulty={selected}
        endsAt={startsAt}
      />
    )
  } else if (
    ['playing', 'finishing'].includes(lobby?.state)
  ) {
    content = problem ? (
      <BattleArena
        key={lobby.match_id}
        difficulty={selected}
        endsAt={endsAt}
        serverProblem={problem}
        liveMatchId={lobby.match_id}
        liveMemberId={me?.member_id}
        playerProgress={me}
        opponentProgress={opponent}
        onSubmissionState={() => refreshRef.current?.()}
        playerName={me?.nickname || '나'}
        opponentName={opponent?.nickname || '상대방'}
        onFinish={noop}
        forfeitBusy={busy}
        onForfeit={() => {
          if (!busy) act('forfeit', lobby.match_id)
        }}
        forceExpired={lobby.state === 'finishing'}
      />
    ) : (
      <p role="status">
        서버의 최종 경기 결과를 기다리는 중입니다.
      </p>
    )
  } else if (
    ['waiting', 'reserved'].includes(queue.state)
  ) {
    content = (
      <MatchingRoom
        difficulty={selected}
        onCancel={
          !busy && queue.state === 'waiting'
            ? () => act('cancelQueue', queue.ticket_id)
            : undefined
        }
      />
    )
  } else {
    content = (
      <BattleMain
        difficulty={difficulty}
        onDifficultyChange={setDifficulty}
        onStart={
          busy
            ? undefined
            : () => {
                setRuntime(INITIAL_RUNTIME)
                act('join', difficulty)
              }
        }
      />
    )
  }

  return (
    <>
      <div
        role="status"
        style={{
          textAlign: 'center',
          fontSize: 13,
          padding: '8px 12px',
        }}
      >
        실제 매칭 개발 모드 ·{' '}
        {connected ? '실시간 연결됨' : '연결 재시도 중'}
      </div>

      {error && (
        <p
          role="alert"
          style={{ textAlign: 'center', color: '#b91c1c' }}
        >
          {error}
        </p>
      )}

      {lobby?.state === 'cancelled' && (
        <p role="status" style={{ textAlign: 'center' }}>
          대결이 취소되었습니다.
        </p>
      )}

      {content}
    </>
  )
}
