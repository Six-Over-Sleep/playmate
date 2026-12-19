export const LOCAL_RUNNER_ORIGIN =
  'http://127.0.0.1:4174'

export function isHttpsOrigin(value) {
  if (typeof value !== 'string') return false

  try {
    const url = new URL(value)

    return url.protocol === 'https:' &&
      url.origin === value &&
      url.hostname.includes('.') &&
      !url.username &&
      !url.password &&
      !['localhost', '127.0.0.1'].includes(url.hostname)

  } catch {
    return false
  }
}

export function resolveRunnerOrigin({
  dev,
  configured,
  appOrigin,
}) {
  if (dev === true) {
    return LOCAL_RUNNER_ORIGIN
  }

  if (
    !isHttpsOrigin(configured) ||
    !isHttpsOrigin(appOrigin)
  ) {
    return null
  }

  // 동일 호스트 사용 방지.
  // 포트만 다른 주소도 쿠키 격리에는 충분하지 않다.
  if (
    new URL(configured).hostname ===
    new URL(appOrigin).hostname
  ) {
    return null
  }

  return configured
}

const env = import.meta.env

export const RUNNER_ORIGIN = resolveRunnerOrigin({
  dev: env?.DEV ?? true,
  configured: env?.VITE_CODING_BATTLE_RUNNER_ORIGIN,
  appOrigin: typeof window !== 'undefined'
    ? window.location.origin
    : undefined,
})
