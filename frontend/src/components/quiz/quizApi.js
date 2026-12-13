import { apiRequest } from '../../services/apiClient'

// 기존 PlayMate API origin / Vite proxy / 로그인 세션 설정을 공통으로 사용합니다.
export function quizApi(path, { method = 'GET', body, signal } = {}) {
  return apiRequest(path.replace(/^\/api(?=\/)/, ''), {
    method,
    credentials: 'include',
    cache: 'no-store',
    ...(signal ? { signal } : {}),
    ...(body === undefined ? {} : { body: JSON.stringify(body) }),
  })
}
