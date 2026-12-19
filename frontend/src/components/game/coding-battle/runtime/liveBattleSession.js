export const AUTH_EXPIRED_EVENT =
  'playmate:battle-auth-expired'

export const POLL_BACKOFF_MS = 60000

export function isBattleAuthExpired(error) {
  return error?.status === 401
}

export function isBattleRateLimited(error) {
  return error?.status === 429 &&
    error?.data?.detail === 'BATTLE_RATE_LIMITED'
}
