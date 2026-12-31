export function hintMode(run) {
  if (run?.run_status !== 'RUNNING' || !Number.isSafeInteger(run.run_id) || run.run_id <= 0) return null
  if (run.is_ranked === true) return 'guide'
  return run.is_ranked === false ? 'practice' : null
}

function failure(error) {
  const status = error?.status
  if (status === 503 && error.data?.code === 'HINT_UNAVAILABLE') {
    return { message: '이 문제의 힌트는 아직 준비되지 않았어요. 계속 풀어 보세요.' }
  }
  if (status === 422) return { message: '힌트 요청이 올바르지 않아요. 게임은 계속할 수 있어요.' }
  return {
    retry: true,
    message: status === 429 ? '요청이 많아요. 잠시 후 다시 시도해 주세요.' : '힌트를 불러오지 못했어요. 다시 시도해 주세요.',
  }
}

// 한 경기의 패널에만 속한다. 취소를 무시하거나 이미 끝난 fetch도 요청 객체로 구별한다.
export function createHints({ runId, controller, load, onSession, update }) {
  let active = null
  let texts = []
  function available() {
    const { run, needsCheck } = controller.getState()
    return run?.run_id === runId && hintMode(run) === 'practice' && !needsCheck &&
      controller.canEdit() && controller.remaining() > 0
  }
  function cancel() {
    const previous = active
    active = null
    previous?.abort()
  }
  function close(clear = false) {
    cancel()
    if (clear) texts = []
    update(null)
  }
  async function show(level) {
    if (active || !available() || (level !== 1 && level !== 2) || (level === 2 && !texts[0])) return
    if (texts[level - 1]) {
      update({ texts })
      return
    }
    const request = new AbortController()
    active = request
    update({ texts, loading: level })
    try {
      const data = await load(runId, level, request.signal)
      if (active !== request || !available()) return
      if (data?.run_id !== runId || data.level !== level || typeof data.text !== 'string' || !data.text.trim()) {
        throw new Error('Invalid hint response')
      }
      texts = [...texts, data.text]
      update({ texts })
    } catch (error) {
      if (active !== request || !available()) return
      if ([401, 403, 404, 409].includes(error?.status)) {
        close(true)
        if (error.status === 401) onSession()
        else void controller.check()
      } else {
        update({ texts, ...failure(error) })
      }
    } finally {
      if (active === request) active = null
    }
  }
  return { show, close, cancel }
}
