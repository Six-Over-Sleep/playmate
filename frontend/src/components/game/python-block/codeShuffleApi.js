import { getAuthUrl } from '../../../config/api'
import { apiRequest } from '../../../services/apiClient'

const BASE = '/gamezone/python-block'
export const REQUEST_TIMEOUT_MS = 15_000

/**
 * 공통 apiRequest에 응답 제한 시간만 더한다. 응답이 영영 오지 않아 제출 버튼이 잠긴 채 남는 것을 막는다.
 * 시간 초과는 status 없는 오류로 바꿔 '처리 여부를 모르는 실패'(응답 유실)로 다루게 한다.
 */
async function request(path, { signal, ...options } = {}) {
  const controller = new AbortController()
  const cancel = () => controller.abort()
  let timedOut = false
  const timer = setTimeout(() => { timedOut = true; controller.abort() }, REQUEST_TIMEOUT_MS)
  if (signal?.aborted) controller.abort()
  else signal?.addEventListener('abort', cancel, { once: true })
  try {
    return await apiRequest(path, { cache: 'no-store', ...options, signal: controller.signal })
  } catch (error) {
    if (timedOut && !signal?.aborted) throw new Error('응답 시간이 초과되었습니다.')
    throw error
  } finally {
    clearTimeout(timer)
    signal?.removeEventListener('abort', cancel)
  }
}

const post = (path, body) => request(path, {
  method: 'POST',
  ...(body ? { body: JSON.stringify(body) } : {}),
})
const query = (params) => new URLSearchParams(params).toString()

/** 응답 형식은 backend/app/schemas/python_block.py가 기준이다. 점수·XP·공식 여부는 서버 값만 사용한다. */
export const codeShuffleApi = {
  config: (signal) => request(`${BASE}/config`, { signal }),
  start: (difficulty, retryOf = null) => post(`${BASE}/runs`, {
    difficulty,
    ...(retryOf ? { retry_of: retryOf } : {}),
  }),
  current: (signal) => request(`${BASE}/runs/current`, { signal }),
  run: (runId, signal) => request(`${BASE}/runs/${runId}`, { signal }),
  hint: (runId, level, signal) => request(`${BASE}/runs/${runId}/hints?${query({ level })}`, { signal }),
  submit: (runId, { requestId, order }) => post(`${BASE}/runs/${runId}/submissions`, {
    request_id: requestId,
    order,
  }),
  abandon: (runId) => post(`${BASE}/runs/${runId}/abandon`),
  result: (runId, signal) => request(`${BASE}/runs/${runId}/result`, { signal }),
  records: ({ difficulty = 'ALL', mode = 'ALL', limit, offset = 0 }, signal) =>
    request(`${BASE}/me/records?${query({ difficulty, mode, limit, offset })}`, { signal }),
  rankings: (difficulty = 'ALL', signal) => request(`${BASE}/rankings?${query({ difficulty })}`, { signal }),
}

const MEMBER_TIMEOUT_MS = 3000

/**
 * 배열 임시 저장을 회원별로 나누기 위한 회원 ID.
 * 확인하지 못하거나 늦으면 null을 돌려준다. 이때는 임시 저장만 꺼지고 게임은 그대로 진행된다.
 */
export async function fetchMemberId() {
  let timer
  const late = new Promise((resolve) => { timer = setTimeout(resolve, MEMBER_TIMEOUT_MS, null) })
  const read = apiRequest('/me', { urlBuilder: getAuthUrl, cache: 'no-store' })
    .then((data) => data?.member?.member_id ?? data?.member_id ?? null, () => null)
  try {
    return await Promise.race([read, late])
  } finally {
    clearTimeout(timer)
  }
}
