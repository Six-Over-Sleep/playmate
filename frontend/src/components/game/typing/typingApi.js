import { apiRequest } from '../../../services/apiClient'

export const typingApi = {
  progress: signal => apiRequest('/gamezone/typing/progress', { signal, cache: 'no-store' }),
  complete: payload => apiRequest('/gamezone/typing/complete', {
    method: 'POST', body: JSON.stringify(payload), cache: 'no-store',
  }),
}
