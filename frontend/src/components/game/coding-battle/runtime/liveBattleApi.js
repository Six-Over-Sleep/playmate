import { apiRequest } from '../../../../services/apiClient'
import { getApiUrl } from '../../../../config/api'

import {
  AUTH_EXPIRED_EVENT,
  isBattleAuthExpired,
} from './liveBattleSession'

const BASE = '/coding-battle'

async function request(path, method, signal, body) {
  try {
    return await apiRequest(BASE + path, {
      method,
      signal: submissionSignal(signal),
      cache: 'no-store',
      ...(body === undefined
        ? {}
        : { body: JSON.stringify(body) }),
    })
  } catch (error) {
    if (
      isBattleAuthExpired(error) &&
      typeof window !== 'undefined'
    ) {
      window.dispatchEvent(
        new Event(AUTH_EXPIRED_EVENT),
      )
    }

    throw error
  }
}

function matchPath(id) {
  if (!/^[1-9]\d{0,18}$/.test(String(id))) {
    throw new Error('잘못된 경기 ID입니다.')
  }
  return `/matches/${id}`
}

function submissionPath(matchId, submissionId) {
  const base = matchPath(matchId) + '/submissions'

  if (submissionId === undefined) {
    return base
  }

  if (!/^[1-9]\d{0,18}$/.test(String(submissionId))) {
    throw new Error('잘못된 제출 ID입니다.')
  }

  return `${base}/${submissionId}`
}

function submissionSignal(signal) {
  const timeout = AbortSignal.timeout(15000)

  return signal
    ? AbortSignal.any([signal, timeout])
    : timeout
}

export const battleApi = {
  result: (id, signal) =>
    request(
      matchPath(id) + '/result',
      'GET',
      signal,
    ),

  forfeit: (id, signal) =>
    request(
      matchPath(id) + '/forfeit',
      'POST',
      signal,
    ),

  submitCode: (matchId, requestId, code, signal) =>
    request(
      submissionPath(matchId),
      'POST',
      signal,
      {
        request_id: requestId,
        code,
      },
    ),

  submissionStatus: (matchId, submissionId, signal) =>
    request(
      submissionPath(matchId, submissionId),
      'GET',
      signal,
    ),

  reportSubmission: (matchId, submissionId, report, signal) =>
    request(
      submissionPath(matchId, submissionId) + '/report',
      'POST',
      signal,
      report,
    ),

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
  url.pathname = '/api/ws/coding-battle'
  url.search = ''
  url.hash = ''

  return url.toString()
}
