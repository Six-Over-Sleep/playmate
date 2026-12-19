import {
  DRAFT_PREFIX,
  isDraftWritingEnabled,
} from './liveBattleDraft.js'

export const RESUME_KEY = `${DRAFT_PREFIX}resume`

const MATCH_STATES = new Set([
  'waiting',
  'countdown',
  'playing',
  'finishing',
  'finished',
  'cancelled',
])

function getStorage() {
  try {
    return globalThis.sessionStorage
  } catch {
    return null
  }
}

function validId(value) {
  return typeof value === 'string' &&
    /^[1-9]\d{0,18}$/.test(value) &&
    BigInt(value) <= 9223372036854775807n
}

function getMemberId(lobby) {
  const players = lobby?.players

  if (!Array.isArray(players)) return null

  const own = players.filter(p => p?.is_me === true)

  return own.length === 1 &&
    validId(own[0].member_id)
      ? own[0].member_id
      : null
}

export function loadMatchPointer(storage = getStorage()) {
  try {
    const data = JSON.parse(storage.getItem(RESUME_KEY))

    if (
      data?.version !== 1 ||
      !validId(data.memberId) ||
      !validId(data.matchId)
    ) {
      return null
    }

    return {
      memberId: data.memberId,
      matchId: data.matchId,
    }
  } catch {
    return null
  }
}

export function rememberMatch(lobby, storage = getStorage()) {
  if (!isDraftWritingEnabled()) return false

  const memberId = getMemberId(lobby)

  if (
    !memberId ||
    !validId(lobby?.match_id) ||
    !MATCH_STATES.has(lobby?.state)
  ) {
    return false
  }

  try {
    const value = JSON.stringify({
      version: 1,
      memberId,
      matchId: lobby.match_id,
    })

    if (storage.getItem(RESUME_KEY) !== value) {
      storage.setItem(RESUME_KEY, value)
    }

    return true
  } catch {
    return false
  }
}

export function forgetMatch(storage = getStorage()) {
  try {
    storage.removeItem(RESUME_KEY)
    return true
  } catch {
    return false
  }
}

export async function recoverRememberedLobby({
  api,
  signal,
  storage = getStorage(),
}) {
  const pointer = loadMatchPointer(storage)

  if (!pointer) return null

  try {
    const lobby = await api.lobby(pointer.matchId, signal)

    // 저장된 경기 ID는 조회 힌트일 뿐이다.
    // 회원 정보와 경기 상태는 서버 응답으로 확인한다.
    if (
      lobby?.match_id !== pointer.matchId ||
      getMemberId(lobby) !== pointer.memberId ||
      !MATCH_STATES.has(lobby?.state)
    ) {
      forgetMatch(storage)
      return null
    }

    return lobby

  } catch (error) {
    if (error?.status === 404) {
      forgetMatch(storage)
      return null
    }

    // 일시적인 서버 장애에는 복구 정보를 삭제하지 않는다.
    throw error
  }
}
