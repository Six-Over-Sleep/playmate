import { useState } from 'react'
import { useRestaurantSession } from './RestaurantSession'
import { scrapSavedFor } from './restaurantScrapSync'

// 외부 이미지 없이 직접 그린 단순 라인 아이콘입니다. 홈 바로가기 아이콘과 같은 선 굵기를 사용합니다.
const CATEGORY_ICONS = {
  ALL: <><rect x="3.5" y="3.5" width="7" height="7" rx="1.8" /><rect x="13.5" y="3.5" width="7" height="7" rx="1.8" /><rect x="3.5" y="13.5" width="7" height="7" rx="1.8" /><rect x="13.5" y="13.5" width="7" height="7" rx="1.8" /></>,
  KOREAN: <><path d="M3 11.5h18a9 8 0 0 1-18 0Z" /><path d="M8 21h8" /><path d="m13 2.5-2.5 6M18 2.5l-2.5 6" /></>,
  CHINESE: <><path d="M3 16a9 7 0 0 1 18 0Z" /><path d="M7.5 12.5 8.5 15M12 11v3.5M16.5 12.5 15.5 15" /><path d="M5 19.5h14" /></>,
  JAPANESE: <><path d="M2.5 12c3-5 11-6.5 15.5 0-4.5 6.5-12.5 5-15.5 0Z" /><path d="m18 12 3.5-3v6Z" /><circle cx="7" cy="11" r=".9" fill="currentColor" /></>,
  WESTERN: <><path d="M7 2.5v19M4 2.5V8a3 3 0 0 0 6 0V2.5" /><path d="M18 21.5v-19c-2.5 1.2-3.75 4.5-3.75 9.5H18" /></>,
  SNACK: <><path d="m3.5 20.5 17-17" /><circle cx="9" cy="15" r="2.6" /><circle cx="14" cy="10" r="2.6" /></>,
  CAFE: <><path d="M4 9h12v5a5 5 0 0 1-5 5H9a5 5 0 0 1-5-5Z" /><path d="M16 10.5h1.5a2.75 2.75 0 0 1 0 5.5H16" /><path d="M8 2.5v3M12 2.5v3" /></>,
  GROUP_DINING: <><path d="M4.5 3h5l-.4 5.5a2.1 2.1 0 0 1-4.2 0Z" /><path d="M7 11v8M4.5 19.5h5" /><path d="M14.5 3h5l-.4 5.5a2.1 2.1 0 0 1-4.2 0Z" /><path d="M17 11v8M14.5 19.5h5" /></>,
  ETC: <><circle cx="12" cy="12" r="8.5" /><circle cx="12" cy="12" r="4" /></>,
}

export function RestaurantCategoryIcon({ code }) {
  return <svg className="restaurant-category-icon" viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor"
    strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" focusable="false">
    {CATEGORY_ICONS[code] ?? CATEGORY_ICONS.ETC}
  </svg>
}

export function RestaurantRating({ restaurant }) {
  const { rating_avg: average, review_count: count } = restaurant
  return <span className="restaurant-rating">
    {average == null
      ? <span className="restaurant-rating-empty">수강생 평점 없음</span>
      : <span className="restaurant-rating-score"><span aria-hidden="true">★</span> {average.toFixed(1)}<span className="restaurant-sr-only">점, 수강생 평균</span></span>}
    <span className="restaurant-rating-count">후기 {count.toLocaleString('ko-KR')}개</span>
  </span>
}

export function RestaurantMeta({ restaurant }) {
  return <div className="restaurant-meta">
    <span className="restaurant-category"><RestaurantCategoryIcon code={restaurant.category_code} />{restaurant.category_name}</span>
    <span className="restaurant-walk" title="교육장 기준 직선거리로 계산한 예상값이에요">예상 도보 {restaurant.walk_minutes}분</span>
  </div>
}

export function RestaurantStatus({ error, loading, onRetry, children }) {
  if (error) return <div className="restaurant-status" role="alert">
    <p>{error.message}</p>
    <button className="restaurant-button" type="button" onClick={onRetry}>다시 시도</button>
  </div>
  if (loading) return <p className="restaurant-status" role="status">불러오는 중…</p>
  return <p className="restaurant-status restaurant-status--empty" role="status">{children}</p>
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

/** 화면별 데이터 안내. 백엔드 API 가이드의 표시 권장 문구를 화면에 맞게 줄였습니다. */
export function RestaurantDataNotice({ collectedAt, detail = false }) {
  // 수집 시각은 공급 기관 갱신일이 아니므로 "수집일"로만 표시합니다.
  const collectedDate = typeof collectedAt === 'string' ? collectedAt.slice(0, 10) : ''
  return <aside className="restaurant-notice" aria-label="맛집 정보 안내">
    <ul>
      <li>출처: 서울특별시 일반·휴게음식점 인허가 정보 (가공)</li>
      {collectedDate && <li>정보 수집일 {collectedDate} 기준이에요. 원본 기관의 갱신일과는 다를 수 있어요.</li>}
      <li>예상 도보시간은 실제 길찾기 경로가 아니라 교육장에서의 직선거리로 계산한 값이에요.</li>
      <li>인허가 정보가 실제 영업을 뜻하지는 않아요. 영업 여부는 방문 전 가게에 확인해 주세요.</li>
      <li>별점과 후기는 PlayMate 수강생이 남긴 것만 집계해요.</li>
      {detail && <li>카카오맵 버튼은 가게명으로 검색한 결과로 이동해요. 정확한 장소 연결을 보장하지 않아요.</li>}
    </ul>
  </aside>
}

// fetchedAt: restaurant 데이터를 가져온 조회의 시작 시각(useRestaurantQuery 결과). 서버 값과 이 탭의 최근 변경 중 최신 것을 표시합니다.
export function RestaurantScrapButton({ restaurant, fetchedAt = 0, onSaved }) {
  const { scraps, setScrap } = useRestaurantSession()
  const [error, setError] = useState('')
  const id = restaurant.restaurant_id
  const pending = Boolean(scraps.pending[id])
  const saved = scrapSavedFor(scraps, id, restaurant.scrapped_by_me, fetchedAt)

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
      disabled={pending}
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
