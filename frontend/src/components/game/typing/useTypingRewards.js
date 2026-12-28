import { useEffect, useMemo, useState } from 'react'
import { getMyLevel } from '../../../services/mypageApi'
import { notifyMyLevelUpdated } from '../../../utils/levelEvents'
import { typingApi } from './typingApi'
import { completionPayload, createRewardController } from './typingRewards'

export function useTypingRewards({ problem, difficulty, input, complete, pasted }) {
  const [reward, setReward] = useState(null)
  const [progress, setProgress] = useState(null)
  const [revision, setRevision] = useState(0)
  const controller = useMemo(() => createRewardController({
    submit: typingApi.complete,
    onResult: result => {
      setReward(result)
      if (['AWARDED', 'ALREADY', 'DAILY_LIMIT'].includes(result.status)) setRevision(n => n + 1)
    },
    onBalance: () => getMyLevel().then(notifyMyLevelUpdated),
  }), [])

  useEffect(() => () => controller.reset(), [controller])
  useEffect(() => {
    const abort = new AbortController()
    typingApi.progress(abort.signal).then(data => setProgress(data)).catch(error => {
      if (error.name !== 'AbortError') setProgress({ error: error.status === 401
        ? '로그인하면 XP 보상을 받을 수 있어요.' : 'XP 보상 정보를 불러오지 못했어요.' })
    })
    return () => abort.abort()
  }, [revision])

  useEffect(() => {
    if (!complete) return
    const payload = completionPayload(problem, difficulty, input, pasted)
    if (payload.status) setReward(payload)
    else controller.send(payload)
  }, [complete, problem, difficulty, input, pasted, controller])

  return {
    reward, progress,
    refresh: () => setRevision(n => n + 1),
    reset: () => { controller.reset(); setReward(null) },
    retry: () => {
      const payload = completionPayload(problem, difficulty, input, pasted)
      if (!payload.status) controller.send(payload, true)
    },
  }
}
