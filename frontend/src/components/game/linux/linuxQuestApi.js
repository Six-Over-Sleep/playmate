import { apiRequest } from '../../../services/apiClient'
import { requestId } from './ids'

const base = '/gamezone/linux-quest'
const post = (path, body) => apiRequest(`${base}${path}`, {
  method: 'POST',
  body: body === undefined ? undefined : JSON.stringify(body),
  cache: 'no-store',
})
const get = (path, signal) => apiRequest(`${base}${path}`, { signal, cache: 'no-store' })

// 클라이언트는 입력만 보낸다. 성공 여부·점수·시간은 서버가 재실행으로 계산한다.
export const linuxQuestApi = {
  catalog: (signal) => get('/catalog', signal),
  progress: (signal) => get('/progress', signal),
  rankings: (difficulty, signal) => get(`/rankings?difficulty=${encodeURIComponent(difficulty)}`, signal),
  startRun: ({ mode, difficulty = null, stageId = null }) => post('/runs', {
    mode, difficulty, stage_id: stageId,
  }),
  getRun: (runId) => get(`/runs/${runId}`),
  command: (runId, command, id = requestId()) => post(`/runs/${runId}/commands`, { command, request_id: id }),
  hint: (runId, id = requestId()) => post(`/runs/${runId}/hints`, { request_id: id }),
  reset: (runId, id = requestId()) => post(`/runs/${runId}/reset`, { request_id: id }),
  skip: (runId, id = requestId()) => post(`/runs/${runId}/skip`, { request_id: id }),
  finish: (runId) => post(`/runs/${runId}/finish`),
  result: (runId) => get(`/runs/${runId}/result`),
  practice: (payload) => post('/practice/execute', payload),
}
