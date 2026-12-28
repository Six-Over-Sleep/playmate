import { resolveRunnerOrigin } from './runnerOrigin.js'

export function resolveBattleMode({
  dev,
  live,
  runnerOrigin,
  appOrigin,
}) {
  if (dev === true) {
    return live === '1' ? 'live' : 'demo'
  }

  if (dev !== false || live !== '1') {
    return 'disabled'
  }

  return resolveRunnerOrigin({
    dev: false,
    configured: runnerOrigin,
    appOrigin,
  }) ? 'live' : 'disabled'
}

export const BATTLE_MODE = resolveBattleMode({
  dev: import.meta.env?.DEV,
  live: import.meta.env?.VITE_CODING_BATTLE_LIVE,
  runnerOrigin: import.meta.env?.VITE_CODING_BATTLE_RUNNER_ORIGIN,
  appOrigin: typeof window !== 'undefined'
    ? window.location.origin
    : undefined,
})
