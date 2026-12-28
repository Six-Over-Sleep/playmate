export function resolveBattleMode({
  dev,
  live,
}) {
  // 운영 빌드는 설정값과 관계없이 비활성화한다.
  if (dev !== true) return 'disabled'

  return live === '1'
    ? 'live'
    : 'demo'
}

export const BATTLE_MODE = resolveBattleMode({
  dev: import.meta.env?.DEV,
  live: import.meta.env?.VITE_CODING_BATTLE_LIVE,
})
