/** One session per displayed round. Never generate another UUID on a network retry. */
export function createSoloRound(api, makeId = () => globalThis.crypto.randomUUID()) {
  let current = null
  const cancelQuietly = run => Promise.resolve().then(() => api.cancel(run.match_id)).catch(() => {})

  function reset() {
    const old = current
    current = null
    // A finish may have committed even when its HTTP response was lost. Do not cancel it.
    if (old?.run && !old.finishBody) void cancelQuietly(old.run)
  }

  function start(payload) {
    const key = JSON.stringify(payload)
    if (current && current.key !== key) reset()
    if (!current) current = { key, startBody: { ...payload, request_id: makeId() }, finishId: makeId() }
    const round = current
    if (round.startTask) return round.startTask
    if (round.run) return Promise.resolve(round.run)
    round.startTask = Promise.resolve().then(() => api.start(round.startBody)).then(run => {
      if (run?.status !== 'RUNNING' || typeof run.match_id !== 'string' || !/^[1-9]\d*$/.test(run.match_id)) {
        if (current === round) current = null
        throw new Error('게임 세션이 종료되었거나 올바르지 않습니다. 다시 시작해주세요.')
      }
      round.run = run
      if (current !== round) {
        void cancelQuietly(run)
        throw new Error('이미 변경된 게임입니다.')
      }
      return run
    }).finally(() => { round.startTask = null })
    return round.startTask
  }

  function finish(matchId, payload) {
    const round = current
    if (!round?.run || round.run.match_id !== matchId) return Promise.reject(new Error('게임 세션을 확인해주세요.'))
    const key = JSON.stringify(payload)
    if (round.finishBody && round.finishKey !== key) return Promise.reject(new Error('이미 제출한 결과와 다릅니다.'))
    if (!round.finishBody) {
      round.finishKey = key
      // Capture a copy, so retries cannot mutate the already submitted request.
      round.finishBody = JSON.parse(JSON.stringify({ ...payload, request_id: round.finishId }))
    }
    if (round.finishTask) return round.finishTask
    if (round.result) return Promise.resolve(round.result)
    round.finishTask = Promise.resolve().then(() => api.finish(matchId, round.finishBody)).then(result => {
      if (result?.status !== 'FINISHED' || result.match_id !== matchId || !['SUCCESS', 'FAILURE'].includes(result.outcome)) {
        throw new Error('게임 세션이 만료되었거나 결과를 확인할 수 없습니다.')
      }
      round.result = result
      return result
    }).finally(() => { round.finishTask = null })
    return round.finishTask
  }
  return { start, finish, reset }
}

export function resolveMazeProblems(level, challenge, version, hearts) {
  const ids = challenge?.problem_ids
  if (challenge?.version !== version || challenge?.hearts !== hearts || !Array.isArray(ids)
    || ids.length !== level.segments.length || new Set(ids).size !== ids.length) {
    throw new Error('미로 문제은행이 변경되었습니다. 새로고침 후 다시 도전해주세요.')
  }
  const problems = ids.map(id => level.problems.find(problem => problem.id === id))
  if (problems.some((problem, i) => !problem || problem.steps !== level.segments[i][1])) {
    throw new Error('미로 문제은행이 변경되었습니다. 새로고침 후 다시 도전해주세요.')
  }
  return problems
}

export function typingReward(result) {
  return {
    status: result.outcome === 'FAILURE' && !result.details?.practice ? 'INCOMPLETE' : result.details?.reward_status,
    earned_xp: result.xp_awarded,
    duration_ms: result.duration_ms,
    recorded: true,
    outcome: result.outcome,
    practice: Boolean(result.details?.practice),
  }
}
