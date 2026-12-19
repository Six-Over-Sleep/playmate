export const DRAFT_PREFIX = 'playmate:battle:draft:v1:'
export const DRAFT_SAVE_DELAY_MS = 500

const MAX_CODE_LENGTH = 30000
let writesDisabled = false

export function isDraftWritingEnabled() {
  return !writesDisabled
}

function getStorage() {
  try {
    return globalThis.sessionStorage
  } catch {
    return null
  }
}

export function draftKey(memberId, matchId) {
  const valid = value =>
    typeof value === 'string' &&
    /^[1-9]\d{0,18}$/.test(value)

  if (!valid(memberId) || !valid(matchId)) {
    throw new Error('Invalid draft identifier')
  }

  return `${DRAFT_PREFIX}${memberId}:${matchId}`
}

function validCode(code) {
  return typeof code === 'string' &&
    code.length <= MAX_CODE_LENGTH &&
    !code.includes('\0')
}

export function loadDraft(memberId, matchId, storage = getStorage()) {
  try {
    const raw = storage.getItem(draftKey(memberId, matchId))

    if (raw === null) {
      return { code: null, available: true }
    }

    const data = JSON.parse(raw)

    return {
      code: data?.version === 1 && validCode(data.code)
        ? data.code
        : null,
      available: true,
    }
  } catch {
    return { code: null, available: false }
  }
}

export function saveDraft(
  memberId, matchId, code, storage = getStorage()
) {
  if (writesDisabled || !validCode(code)) return false

  try {
    storage.setItem(
      draftKey(memberId, matchId),
      JSON.stringify({ version: 1, code }),
    )
    return true
  } catch {
    return false
  }
}

export function removeDraft(
  memberId, matchId, storage = getStorage()
) {
  try {
    storage.removeItem(draftKey(memberId, matchId))
    return true
  } catch {
    return false
  }
}

export function clearDrafts(storage = getStorage()) {
  try {
    // 다른 서비스의 SessionStorage는 삭제하지 않는다.
    for (let i = storage.length - 1; i >= 0; i -= 1) {
      const key = storage.key(i)

      if (key?.startsWith(DRAFT_PREFIX)) {
        storage.removeItem(key)
      }
    }
    return true
  } catch {
    return false
  }
}

export function clearDraftsOnLogout() {
  // 로그아웃 직후 pagehide에서 다시 저장되는 것을 방지한다.
  writesDisabled = true
  return clearDrafts()
}

export function connectionLabel(state) {
  return {
    connected: '접속 중',
    reconnecting: '재접속 대기 중',
    expired: '연결 유예시간 초과',
    unknown: '접속 상태 확인 불가',
  }[state] || '접속 상태 확인 불가'
}
