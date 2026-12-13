import { apiRequest } from './apiClient'

function read(path, params, signal) {
  const search = new URLSearchParams()
  for (const [key, value] of Object.entries(params)) {
    if (value != null && value !== '') search.set(key, value)
  }
  // URLSearchParams.size는 구형 브라우저(Safari 17 미만 등)에 없어 문자열 길이로 판단한다.
  const query = search.toString()
  return apiRequest(`${path}${query ? `?${query}` : ''}`, { signal, cache: 'no-store' })
}

const base = '/restaurants'
const reviews = (id) => `${base}/${id}/reviews`

export const restaurantApi = {
  list: (params, signal) => read(base, params, signal),
  categories: (signal) => read(`${base}/categories`, {}, signal),
  detail: (id, signal) => read(`${base}/${id}`, {}, signal),
  reviews: (id, params, signal) => read(reviews(id), params, signal),
  saveReview: (id, reviewId, payload) => apiRequest(
    reviewId == null ? reviews(id) : `${reviews(id)}/${reviewId}`,
    { method: reviewId == null ? 'POST' : 'PATCH', body: JSON.stringify(payload) },
  ),
  deleteReview: (id, reviewId) => apiRequest(`${reviews(id)}/${reviewId}`, { method: 'DELETE' }),
  scraps: (params, signal) => read(`${base}/scraps`, params, signal),
  setScrap: (id, saved) => apiRequest(`${base}/${id}/scrap`, { method: saved ? 'PUT' : 'DELETE' }),
}
