import { isOrderOf } from './blockOrder.js'

// 배열하던 순서(localStorage): 값은 공개 블록 ID 배열뿐이다.
export const DRAFT_PREFIX = 'playmate:code-shuffle:order:v1:'
// 결과를 확인하지 못한 제출(sessionStorage, 같은 탭의 새로고침까지 유지): { requestId, order }만 둔다.
export const PENDING_PREFIX = 'playmate:code-shuffle:pending:v1:'
// 두 값 모두 회원과 경기별로 키를 나누고, 정답·해설·인증 정보는 저장하지 않는다.

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i

function browserStorage(name) {
  try {
    return globalThis[name] ?? null
  } catch {
    return null // 저장소가 차단된 브라우저에서도 게임은 계속할 수 있다
  }
}

/** 저장소 접근은 언제든 실패할 수 있으므로 실패하면 null로 처리한다. */
const attempt = (action) => {
  try {
    return action()
  } catch {
    return null
  }
}

const keysOf = (storage) => Array.from({ length: storage.length }, (_, index) => storage.key(index)).filter(Boolean)

/** 한 회원의 경기별 저장 영역. 읽은 값이 유효하지 않으면 지우고 null을 돌려준다. */
function memberArea(storage, prefix, memberId) {
  const enabled = storage != null && /^[1-9]\d*$/.test(String(memberId ?? ''))
  const memberPrefix = `${prefix}${memberId}:`
  const run = (action) => (enabled ? attempt(action) : null)

  return {
    load: (runId, isValid) => run(() => {
      const key = memberPrefix + runId
      const raw = storage.getItem(key)
      if (raw === null) return null
      const value = attempt(() => JSON.parse(raw))
      if (isValid(value)) return value
      storage.removeItem(key)
      return null
    }),
    save: (runId, value) => run(() => storage.setItem(memberPrefix + runId, JSON.stringify(value))),
    remove: (runId) => run(() => storage.removeItem(memberPrefix + runId)),
    keepOnly: (runId) => run(() => keysOf(storage)
      .filter((key) => key.startsWith(memberPrefix) && key !== memberPrefix + runId)
      .forEach((key) => storage.removeItem(key))),
  }
}

export function createDraftStorage(
  memberId,
  storage = browserStorage('localStorage'),
  session = browserStorage('sessionStorage'),
) {
  const orders = memberArea(storage, DRAFT_PREFIX, memberId)
  const pendings = memberArea(session, PENDING_PREFIX, memberId)

  return {
    /** 저장된 순서가 서버가 준 블록과 정확히 일치할 때만 돌려준다. */
    load: (runId, blocks) => orders.load(runId, (order) => isOrderOf(order, blocks)),
    save: orders.save,
    /** 결과를 확인하지 못한 제출. UUID 형식과 블록 구성이 모두 맞을 때만 돌려준다. */
    loadPending(runId, blocks) {
      const saved = pendings.load(runId, (value) => typeof value?.requestId === 'string'
        && UUID.test(value.requestId) && isOrderOf(value.order, blocks))
      return saved && { requestId: saved.requestId, order: saved.order }
    },
    savePending: (runId, { requestId, order }) => pendings.save(runId, { requestId, order }),
    removePending: pendings.remove,
    /** 회원을 확인하지 못했는데 이 경기의 미확정 제출이 남아 있는지. 확인 전에 새 제출을 만들면 기회가 두 번 줄 수 있다. */
    hasUnverifiedPending: (runId) => memberId == null && session != null && Boolean(attempt(() =>
      keysOf(session).some((key) => key.startsWith(PENDING_PREFIX) && key.endsWith(`:${runId}`)))),
    /** 끝난 경기의 임시 저장을 모두 지운다. */
    remove(runId) {
      orders.remove(runId)
      pendings.remove(runId)
    },
    /** 진행 중인 경기는 회원당 하나이므로 이 회원의 다른 경기 임시 저장을 정리한다. */
    keepOnly(runId) {
      orders.keepOnly(runId)
      pendings.keepOnly(runId)
    },
  }
}
