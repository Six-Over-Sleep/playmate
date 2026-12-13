import { useCallback, useEffect, useState } from 'react'
import { Link, useLocation } from 'react-router-dom'
import { useRestaurantQuery } from '../../components/restaurant/RestaurantSession'
import { RestaurantMeta, RestaurantRating, RestaurantScrapButton, RestaurantStatus } from '../../components/restaurant/RestaurantUI'
import { restaurantApi } from '../../services/restaurantApi'
import RestaurantReviews from './RestaurantReviews'

export default function RestaurantDetail({ id }) {
  const { state } = useLocation()
  const backTo = state?.backTo ?? '/restaurants'
  const detail = useRestaurantQuery(useCallback((signal) => restaurantApi.detail(id, signal), [id]))
  const [reviewChange, setReviewChange] = useState(null)

  useEffect(() => {
    window.scrollTo(0, 0)
  }, [id])

  function refreshAfterReview(result) {
    setReviewChange({
      base: detail.data,
      values: { my_review: result.review ?? null, rating_avg: result.rating_avg, review_count: result.review_count },
    })
    detail.reload()
  }

  const restaurant = reviewChange && reviewChange.base === detail.data
    ? { ...detail.data, ...reviewChange.values }
    : detail.data
  const unavailable = detail.error?.status === 404
  const info = restaurant ? [
    ['주소', restaurant.road_address],
    ['가격대', restaurant.price_range],
    ['추천 메뉴', restaurant.recommended_menu],
    ['영업시간', restaurant.business_hours],
  ].filter(([, value]) => value) : []
  const mapUrl = restaurant?.kakao_place_url || restaurant?.map_search_url

  return <main className="restaurant-page restaurant-detail-page">
    <Link className="restaurant-back" to={backTo}>‹ {backTo.startsWith('/mypage') ? '스크랩한 맛집' : '맛집 목록'}</Link>
    {!restaurant || unavailable ? (
      <RestaurantStatus error={unavailable ? null : detail.error} loading={detail.loading} onRetry={detail.reload}>
        현재 볼 수 없는 가게예요.
      </RestaurantStatus>
    ) : <>
      {detail.error && <RestaurantStatus error={detail.error} onRetry={detail.reload} />}
      <article className="restaurant-panel restaurant-detail-info">
        <div className="restaurant-detail-heading">
          <div>
            <RestaurantMeta restaurant={restaurant} />
            <h1>{restaurant.name}</h1>
            <RestaurantRating restaurant={restaurant} />
          </div>
          <RestaurantScrapButton restaurant={restaurant} />
        </div>
        {info.length > 0 && <dl className="restaurant-info-list">
          {info.map(([label, value]) => <div key={label}><dt>{label}</dt><dd>{value}</dd></div>)}
        </dl>}
        {mapUrl && <a className="restaurant-button restaurant-map" href={mapUrl} target="_blank" rel="noopener noreferrer">
          {restaurant.kakao_place_url ? '카카오맵 후기 보러 가기' : '카카오맵에서 검색'} <span aria-hidden="true">↗</span>
        </a>}
        <p className="restaurant-source">출처 · 서울특별시 일반·휴게음식점 인허가 정보 (가공). 도보시간은 직선거리 기준 예상입니다.</p>
      </article>
      <RestaurantReviews restaurant={restaurant} onChanged={refreshAfterReview} />
    </>}
  </main>
}
