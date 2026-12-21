import { apiRequest } from '../../../services/apiClient'

const base = '/gamezone/maze'

// 한 판에 호출은 진행 현황 1번, 클리어 1번뿐이다. 플레이 중 판정은 문제은행 결과표로 처리한다.
export const mazeApi = {
  progress: (signal) => apiRequest(`${base}/progress`, { signal, cache: 'no-store' }),
  clear: (payload) => apiRequest(`${base}/clear`, {
    method: 'POST',
    body: JSON.stringify(payload),
    cache: 'no-store',
  }),
}
