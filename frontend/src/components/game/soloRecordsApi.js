import { apiRequest } from '../../services/apiClient'

// Default off: deploy the migration and enable the backend before building an enabled client.
export const SOLO_RECORDS_ENABLED = import.meta.env.VITE_SOLO_RECORDS_ENABLED === '1'
const base = '/gamezone/solo-records'
const post = (path, payload) => apiRequest(path, {
  method: 'POST', cache: 'no-store', ...(payload === undefined ? {} : { body: JSON.stringify(payload) }),
})

function gameApi(game) {
  return {
    start: payload => post(`${base}/${game}/runs`, payload),
    finish: (id, payload) => post(`${base}/${game}/runs/${encodeURIComponent(id)}/finish`, payload),
    cancel: id => post(`${base}/${game}/runs/${encodeURIComponent(id)}/cancel`),
  }
}
export const soloRecordsApi = { typing: gameApi('typing'), maze: gameApi('maze') }
