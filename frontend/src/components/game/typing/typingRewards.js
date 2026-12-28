export function completionPayload(problem, difficulty, input, pasted) {
  if (pasted) return { status: 'PASTED' }
  // Use exact equality, not the rounded accuracy displayed in the result.
  if (input !== problem.code) return { status: 'INCOMPLETE' }
  return { problem_id: problem.id, version: problem.version, difficulty, code: input, pasted: false }
}

export function rewardMessage(result) {
  if (!result || result.status === 'PENDING') return 'XP 지급을 확인하고 있어요…'
  switch (result.status) {
    case 'AWARDED': return `+${result.earned_xp} XP를 받았어요!`
    case 'ALREADY': return '이미 XP를 받은 예제예요. 같은 예제는 최초 1회만 지급돼요.'
    case 'DAILY_LIMIT': return '오늘 타자게임 XP 한도에 도달했어요. 한국 시간 내일 다시 도전해주세요.'
    case 'PASTED': return '붙여넣기한 판은 연습으로 처리되어 XP가 지급되지 않아요.'
    case 'INCOMPLETE': return '예제와 다른 글자가 있어 이번 판은 XP가 지급되지 않아요. 다시 도전해 정확도 100%로 입력해주세요.'
    case 'UNAVAILABLE': return '지금은 XP 지급을 사용할 수 없어요. 잠시 후 다시 확인해주세요.'
    case 'AUTH_REQUIRED': return '로그인해야 XP를 받을 수 있어요.'
    case 'REJECTED': return result.message
    default: return 'XP 지급 결과를 확인하지 못했어요. 재시도해도 중복 지급되지 않아요.'
  }
}

// A result belongs to a round. Late replies still refresh the balance, but cannot
// overwrite a newer round; duplicate completion effects share the same request.
export function createRewardController({ submit, onResult, onBalance }) {
  let round = 0
  let pending = null
  let settled = null
  return {
    reset() { round += 1; pending = null; settled = null },
    send(payload, retry = false) {
      if (pending) return pending
      if (settled && !retry) return Promise.resolve(settled)
      const current = round
      onResult({ status: 'PENDING' })
      const task = Promise.resolve().then(() => submit(payload)).then(result => {
        if (['AWARDED', 'ALREADY'].includes(result.status)) {
          // Balance refresh failure must never turn a committed award into an error.
          Promise.resolve().then(() => onBalance()).catch(() => {})
        }
        return result
      }, error => ({
        status: error.status === 401 ? 'AUTH_REQUIRED'
          : [409, 422].includes(error.status) ? 'REJECTED' : 'ERROR',
        message: error.message,
      })).then(result => {
        if (current === round) {
          settled = result
          onResult(result)
        }
        return result
      }).finally(() => { if (current === round) pending = null })
      pending = task
      return task
    },
  }
}
