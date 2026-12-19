export const HEARTBEAT_INTERVAL_MS = 15000
export const MAX_RECONNECT_DELAY_MS = 15000

export function reconnectDelay(attempt, random = Math.random()) {
  if (!Number.isInteger(attempt) || attempt < 0) {
    throw new Error('Invalid reconnect attempt')
  }

  if (!Number.isFinite(random) || random < 0 || random > 1) {
    throw new Error('Invalid reconnect jitter')
  }

  const base = 1000 * 2 ** Math.min(attempt, 4)

  return Math.min(
    MAX_RECONNECT_DELAY_MS,
    base + Math.floor(random * 250),
  )
}

export function shouldReconnect(closeCode) {
  return ![1008, 4001, 4003].includes(closeCode)
}
