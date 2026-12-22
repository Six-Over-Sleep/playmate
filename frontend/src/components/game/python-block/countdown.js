/**
 * 서버가 계산한 남은 시간을 단조 시계(performance.now) 위의 마감 시각으로 옮긴다.
 * 기기 시계가 틀리거나 바뀌어도 영향이 없고, 새 응답을 받을 때마다 다시 맞춘다. 최종 판정은 서버만 한다.
 */
export function remainingOf(run) {
  const limit = run.time_limit_ms
  let remaining = run.remaining_ms
  if (!Number.isFinite(remaining)) remaining = Date.parse(run.deadline_at) - Date.parse(run.server_now)
  if (!Number.isFinite(remaining)) return 0
  return Math.min(Math.max(0, remaining), Number.isFinite(limit) ? limit : Infinity)
}

export const localDeadline = (run, now) => now + remainingOf(run)

export const remainingAt = (deadline, now) => (deadline === null ? 0 : Math.max(0, deadline - now))

/** 남은 시간은 올림으로 표시한다. 0:00은 실제로 시간이 끝났을 때만 보인다. */
export function formatClock(milliseconds) {
  const seconds = Math.ceil(Math.max(0, milliseconds) / 1000)
  return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, '0')}`
}

/** 진행 바 표시값. ratio는 0~1, level은 전체의 30% 이하면 warning, 10초 이하면 danger. */
export function timeGauge(remaining, limit) {
  const left = Math.max(0, remaining)
  const ratio = limit > 0 ? Math.min(1, left / limit) : 0
  if (left <= 10_000) return { ratio, level: 'danger' }
  return { ratio, level: ratio <= 0.3 ? 'warning' : 'normal' }
}
