import { describeError } from './errors.js'

/**
 * 사용자가 시작 버튼을 눌렀을 때만 호출한다.
 * 응답을 받지 못했으면 시작 요청을 반복하지 않고 현재 경기 조회로 실제로 만들어졌는지 확인한다.
 * 반환 type: started | in-progress | not-started | unknown | error
 */
export async function startRun(api, { difficulty, retryOf = null }) {
  let failure
  try {
    const { created, run } = await api.start(difficulty, retryOf)
    return { type: 'started', run, resumed: !created }
  } catch (error) {
    failure = describeError(error)
  }
  if (!failure || failure.session) return { type: 'error', error: failure }
  if (failure.code !== 'RUN_IN_PROGRESS' && !failure.uncertain) return { type: 'error', error: failure }

  try {
    const { run } = await api.current()
    if (failure.code === 'RUN_IN_PROGRESS') {
      return run ? { type: 'in-progress', run, error: failure } : { type: 'not-started', error: failure }
    }
    // 준비 상태 오류(문제은행 등)는 경기가 없다는 것까지 확인했으므로 사유를 그대로 안내한다
    if (!run) return { type: failure.code ? 'error' : 'not-started', error: failure }
    return { type: 'started', run, resumed: run.difficulty !== difficulty }
  } catch (error) {
    const info = describeError(error)
    return info?.session ? { type: 'error', error: info } : { type: 'unknown', error: failure }
  }
}

/** 응답을 기다리는 동안 다시 누르면 요청 없이 null을 돌려준다(시작 버튼 연속 클릭 방지). */
export function createStarter(api) {
  let pending = false
  return (payload) => {
    if (pending) return null
    pending = true
    return startRun(api, payload).finally(() => { pending = false })
  }
}

export function startMessage({ type, error }) {
  if (type === 'not-started') return '경기가 시작되지 않았어요. 다시 시작해주세요.'
  if (type === 'unknown') {
    return '경기가 시작됐는지 확인하지 못했어요. 연결을 확인한 뒤 다시 눌러주세요. 이미 시작된 경기가 있으면 이어서 열려요.'
  }
  return error?.message ?? ''
}
