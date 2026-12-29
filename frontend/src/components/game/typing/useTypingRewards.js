import { useEffect, useMemo, useRef, useState } from 'react'
import { getMyLevel } from '../../../services/mypageApi'
import { notifyMyLevelUpdated } from '../../../utils/levelEvents'
import { typingApi } from './typingApi'
import { completionPayload, createRewardController } from './typingRewards'
import { SOLO_RECORDS_ENABLED, soloRecordsApi } from '../soloRecordsApi'
import { createSoloRound, typingReward } from '../soloRound'

const initialSession = () => ({ phase: SOLO_RECORDS_ENABLED ? 'idle' : 'legacy' })

export function useTypingRewards({ problem, difficulty, input, complete, pasted }) {
  const [reward, setReward] = useState(null)
  const [progress, setProgress] = useState(null)
  const [revision, setRevision] = useState(0)
  const [session, setSession] = useState(initialSession)
  const generation = useRef(0)
  const starting = useRef(false)
  const round = useMemo(() => createSoloRound(soloRecordsApi.typing), [])
  const controller = useMemo(() => createRewardController({
    submit: async payload => {
      if (!payload.match_id) return typingApi.complete(payload)
      return typingReward(await round.finish(payload.match_id, { code: payload.code, pasted: payload.pasted }))
    },
    onResult: result => {
      setReward(result)
      if (['AWARDED', 'ALREADY', 'DAILY_LIMIT'].includes(result.status)) setRevision(n => n + 1)
    },
    onBalance: () => getMyLevel().then(notifyMyLevelUpdated),
  }), [round])

  useEffect(() => () => {
    generation.current += 1
    starting.current = false
    controller.reset()
    round.reset()
  }, [controller, round])
  useEffect(() => {
    const abort = new AbortController()
    typingApi.progress(abort.signal).then(data => setProgress(data)).catch(error => {
      if (error.name !== 'AbortError') setProgress({ error: error.status === 401
        ? '로그인하면 XP 보상을 받을 수 있어요.' : 'XP 보상 정보를 불러오지 못했어요.' })
    })
    return () => abort.abort()
  }, [revision])

  const ready = ['active', 'legacy'].includes(session.phase)
  const locked = SOLO_RECORDS_ENABLED && (session.phase === 'starting' || (complete && ready && (!reward || reward.status === 'PENDING')))

  useEffect(() => {
    if (!complete || !ready || !problem) return
    const payload = session.phase === 'active'
      ? { match_id: session.matchId, code: input, pasted }
      : completionPayload(problem, difficulty, input, pasted)
    if (payload.status) setReward(payload)
    else controller.send(payload)
  }, [complete, ready, session, problem, difficulty, input, pasted, controller])

  async function start() {
    if (!SOLO_RECORDS_ENABLED || !problem || starting.current || ready || complete) return
    starting.current = true
    const token = generation.current
    setSession({ phase: 'starting' })
    try {
      const run = await round.start({ difficulty, problem_id: problem.id, version: problem.version })
      if (token !== generation.current) return
      if (run.difficulty !== difficulty || run.challenge?.problem_id !== problem.id || run.challenge?.version !== problem.version) {
        round.reset()
        throw new Error('예제 정보가 변경되었습니다. 새로고침 후 다시 시작해주세요.')
      }
      setSession({ phase: 'active', matchId: run.match_id })
    } catch (error) {
      if (token === generation.current) setSession({ phase: 'error', message: error.message })
    } finally {
      if (token === generation.current) starting.current = false
    }
  }

  function reset() {
    generation.current += 1
    starting.current = false
    controller.reset()
    round.reset()
    setReward(null)
    setSession(initialSession())
  }

  return {
    reward, progress, session, ready, locked, start,
    playUntracked: () => {
      // Explicit fallback only before play; never retry a failed finish through the old XP endpoint.
      if (session.phase !== 'error') return
      round.reset()
      setSession({ phase: 'legacy', untracked: true })
    },
    refresh: () => setRevision(n => n + 1),
    reset,
    retry: () => {
      if (session.phase === 'active') {
        controller.send({ match_id: session.matchId, code: input, pasted }, true)
        return
      }
      const payload = completionPayload(problem, difficulty, input, pasted)
      if (!payload.status) controller.send(payload, true)
    },
  }
}
