// 맛집 스크랩 상태 동기화 (React 없이 테스트할 수 있도록 분리한 순수 JS 모듈)
//
// 원칙
// - 최종 기준은 Backend가 돌려준 스크랩 상태입니다. 이 모듈은 확정 상태를 영구 캐시하지 않습니다.
// - 이 탭에서 끝난 변경 결과(override)는 "그 변경이 끝난 뒤 시작된 조회"가 도착하기 전까지만 화면에 우선 적용합니다.
//   조회 시작 시각과 변경 완료 시각은 같은 논리 시계(clock)로 비교하므로, 늦게 도착한 오래된 조회가 최신 변경을 덮지 못하고
//   변경 이후에 시작된 조회는 항상 서버 값을 그대로 보여 줍니다.
// - 다른 탭의 메시지는 상태 값이 아니라 "다시 조회하라"는 신호입니다(revision 증가). 메시지를 받은 탭은 다시 보내지 않으므로
//   탭 사이에서 메시지가 반복 전파되지 않습니다.
// - 같은 가게에 요청이 진행 중일 때 온 신호는 버리지 않고 표시해 두었다가, 요청이 끝난 뒤 한 번 다시 조회합니다.
// - 채널 이름과 메시지에 회원 식별자를 넣어 같은 회원의 탭끼리만 신호를 주고받습니다(UI 상태 격리 목적이며 서버 인증과 무관).
//   메시지에는 회원 식별자와 음식점 ID만 담고 토큰·세션 값은 담지 않습니다.

export const SCRAP_MESSAGE_TYPE = 'playmate-restaurant-scrap-changed'
const CHANNEL_PREFIX = 'playmate-restaurant-scraps:'

const EMPTY_STATE = Object.freeze({ overrides: Object.freeze({}), pending: Object.freeze({}), revision: 0 })

function normalizeMemberId(memberId) {
  if (memberId == null) return null
  const value = String(memberId)
  return /^[A-Za-z0-9_-]{1,64}$/.test(value) ? value : null
}

function validRestaurantId(value) {
  return Number.isSafeInteger(value) && value > 0
}

function without(map, key) {
  if (!Object.hasOwn(map, key)) return map
  const next = { ...map }
  delete next[key]
  return next
}

export function scrapChannelName(memberId) {
  const member = normalizeMemberId(memberId)
  return member ? `${CHANNEL_PREFIX}${member}` : null
}

/**
 * 화면에 보여 줄 스크랩 여부.
 * fetchedAt은 이 데이터를 가져온 조회가 시작된 논리 시각입니다. 그 이후에 끝난 이 탭의 변경만 서버 값보다 우선합니다.
 */
export function scrapSavedFor(state, restaurantId, serverSaved, fetchedAt = 0) {
  const override = state?.overrides?.[restaurantId]
  if (override && override.at > fetchedAt) return override.saved
  return Boolean(serverSaved)
}

export function createScrapSync({ memberId, api, onUnauthorized = () => {}, Channel = globalThis.BroadcastChannel } = {}) {
  const member = normalizeMemberId(memberId)
  const listeners = new Set()
  const dirty = new Set()
  let state = EMPTY_STATE
  let clock = 0
  let channel = null
  let active = false

  function emit(next) {
    state = next
    listeners.forEach((listener) => listener())
  }

  function invalidate() {
    if (active) emit({ ...state, revision: state.revision + 1 })
  }

  function receive(data) {
    if (!active || !data || typeof data !== 'object') return
    if (data.type !== SCRAP_MESSAGE_TYPE || data.memberId !== member || !validRestaurantId(data.restaurantId)) return
    // 이 탭의 같은 가게 요청이 진행 중이면 지금 다시 조회해도 그 요청 결과가 곧 덮으므로, 끝난 뒤 한 번만 다시 조회합니다.
    if (state.pending[data.restaurantId]) dirty.add(data.restaurantId)
    else invalidate()
  }

  function notifyOtherTabs(restaurantId) {
    if (!channel) return
    try {
      channel.postMessage({ type: SCRAP_MESSAGE_TYPE, memberId: member, restaurantId })
    } catch {
      // 채널이 이미 닫혔거나 전송할 수 없어도 이 탭의 스크랩 결과에는 영향을 주지 않습니다.
    }
  }

  /** 렌더링 중에 호출되지 않는 곳(effect)에서 조회를 시작할 때 부릅니다. 반환값을 조회 결과의 fetchedAt으로 씁니다. */
  function beginRead() {
    clock += 1
    return clock
  }

  async function setScrap(restaurantId, saved) {
    // 같은 탭의 중복 클릭은 요청을 보내지 않습니다. 서버 PUT/DELETE는 멱등이라 여러 탭이 동시에 보내도 결과가 안전합니다.
    if (!active || state.pending[restaurantId]) return null
    emit({ ...state, pending: { ...state.pending, [restaurantId]: true } })

    let result
    try {
      result = await api.setScrap(restaurantId, saved)
    } catch (error) {
      if (!active) throw error
      const wasDirty = dirty.delete(restaurantId)
      emit({ ...state, pending: without(state.pending, restaurantId) })
      if (error?.status === 401) onUnauthorized()
      else if (wasDirty) invalidate()
      // 실패 시 화면 상태는 요청 전 그대로 두고 버튼을 다시 누를 수 있게 합니다(PUT/DELETE 멱등이라 재시도가 안전).
      throw error
    }

    // 회원 전환·로그아웃·언마운트 이후 도착한 이전 회원의 응답은 새 상태를 바꾸지 않습니다.
    if (!active) return null
    clock += 1
    const wasDirty = dirty.delete(restaurantId)
    emit({
      ...state,
      pending: without(state.pending, restaurantId),
      overrides: { ...state.overrides, [restaurantId]: { saved: result?.scrapped_by_me === true, at: clock } },
    })
    notifyOtherTabs(restaurantId)
    if (wasDirty) invalidate()
    return result
  }

  /**
   * 채널을 열고 상태 변경을 허용합니다. 반환한 함수로 정리합니다(React effect에서 사용, StrictMode 재실행 대응).
   * 회원이 바뀌면 세션 컴포넌트가 새로 만들어지므로 이전 인스턴스는 다시 연결되지 않고, 늦게 온 응답도 무시됩니다.
   */
  function connect() {
    active = true
    if (member && typeof Channel === 'function') {
      try {
        channel = new Channel(`${CHANNEL_PREFIX}${member}`)
        channel.onmessage = (event) => receive(event?.data)
      } catch {
        channel = null // BroadcastChannel을 쓸 수 없어도 이 탭의 스크랩 기능은 그대로 동작합니다.
      }
    }
    return () => {
      active = false
      dirty.clear()
      if (channel) {
        channel.onmessage = null
        try { channel.close() } catch { /* 이미 닫힌 채널 */ }
        channel = null
      }
    }
  }

  return {
    getSnapshot: () => state,
    subscribe(listener) {
      listeners.add(listener)
      return () => listeners.delete(listener)
    },
    beginRead,
    setScrap,
    connect,
  }
}
