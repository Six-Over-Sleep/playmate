import { useState } from 'react'
import { useRestaurantSession } from './RestaurantSession'

export function RestaurantRating({ restaurant }) {
  const { rating_avg: average, review_count: count } = restaurant
  return <span className="restaurant-rating">
    {average == null ? '수강생 평점 없음' : <><span aria-hidden="true">★</span> 수강생 {average.toFixed(1)}</>}
    {' · '}후기 {count}개
  </span>
}

export function RestaurantMeta({ restaurant }) {
  return <div className="restaurant-meta">
    <span className="restaurant-category">{restaurant.category_name}</span>
    <span>예상 도보 {restaurant.walk_minutes}분</span>
  </div>
}

export function RestaurantStatus({ error, loading, onRetry, children }) {
  if (error) return <div className="restaurant-status" role="alert">
    <p>{error.message}</p>
    <button className="restaurant-button" type="button" onClick={onRetry}>다시 시도</button>
  </div>
  if (loading) return <p className="restaurant-status" role="status">불러오는 중…</p>
  return <p className="restaurant-status" role="status">{children}</p>
}

export function RestaurantPagination({ page, total, pageSize, onChange, label }) {
  const last = Math.ceil(total / pageSize)
  if (last <= 1) return null
  return <nav className="restaurant-pagination" aria-label={label}>
    <button className="restaurant-button" type="button" disabled={page <= 1} onClick={() => onChange(page - 1)}>이전</button>
    <span>{page} / {last} 페이지</span>
    <button className="restaurant-button" type="button" disabled={page >= last} onClick={() => onChange(page + 1)}>다음</button>
  </nav>
}

export function RestaurantScrapButton({ restaurant, onSaved }) {
  const { scraps, setScrap } = useRestaurantSession()
  const [error, setError] = useState('')
  const id = restaurant.restaurant_id
  const state = scraps[id]
  const saved = state?.saved ?? restaurant.scrapped_by_me

  async function toggle() {
    setError('')
    try {
      const result = await setScrap(id, !saved)
      if (result) onSaved?.(result)
    } catch (failure) {
      setError(failure.message)
    }
  }

  return <div className="restaurant-scrap">
    <button
      className="restaurant-button restaurant-scrap-button"
      type="button"
      aria-pressed={saved}
      aria-label={`${restaurant.name} 스크랩`}
      disabled={state?.pending}
      onClick={toggle}
    >
      <svg aria-hidden="true" viewBox="0 0 24 24" width="16" height="16" fill={saved ? 'currentColor' : 'none'} stroke="currentColor" strokeWidth="1.8">
        <path d="M6 4h12v17l-6-4-6 4z" strokeLinejoin="round" />
      </svg>
      {saved ? '스크랩 취소' : '스크랩'}
    </button>
    {error && <p className="restaurant-error" role="alert">{error}</p>}
  </div>
}
