import { apiRequest } from '../../../../services/apiClient'
import { getApiUrl } from '../../../../config/api'

const BASE = '/coding-battle'

function request(path, method, signal, body) {
  return apiRequest(BASE + path, {
    method,
    signal,
    cache: 'no-store',
    ...(body === undefined
      ? {}
      : { body: JSON.stringify(body) }),
  })
}

function matchPath(id) {
  if (!/^[1-9]\d{0,18}$/.test(String(id))) {
    throw new Error('잘못된 경기 ID입니다.')
  }
  return `/matches/${id}`
}

export const battleApi = {
  status: signal =>
    request('/queue', 'GET', signal),

  join: (difficulty, signal) =>
    request('/queue', 'POST', signal, { difficulty }),

  reconcile: signal =>
    request('/queue/reconcile', 'POST', signal),

  cancelQueue: (ticket, signal) =>
    request(
      `/queue/${encodeURIComponent(ticket)}`,
      'DELETE',
      signal,
    ),

  lobby: (id, signal) =>
    request(matchPath(id), 'GET', signal),

  ready: (id, signal) =>
    request(
      matchPath(id) + '/ready',
      'POST',
      signal,
      { runtime_ready: true },
    ),

  cancelMatch: (id, signal) =>
    request(matchPath(id) + '/cancel', 'POST', signal),
}

export function getBattleSocketUrl() {
  const url = new URL(
    getApiUrl('coding-battle/queue'),
    window.location.origin,
  )

  url.protocol = url.protocol === 'https:' ? 'wss:' : 'ws:'
  url.pathname = '/ws/coding-battle'
  url.search = ''
  url.hash = ''

  return url.toString()
}
