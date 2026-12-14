import { useCallback, useEffect, useState } from 'react'
import { Link, useLocation } from 'react-router-dom'
import { useRestaurantQuery } from '../../components/restaurant/RestaurantSession'
import {
  RestaurantDataNotice, RestaurantMeta, RestaurantRating, RestaurantScrapButton, RestaurantStatus,
} from '../../components/restaurant/RestaurantUI'
import RestaurantMap from '../../components/restaurant/RestaurantMap'
import { restaurantApi } from '../../services/restaurantApi'
import RestaurantReviews from './RestaurantReviews'

// 영업시간은 "월 10:00 ~ 20:00 / 화 ..." 형태라 요일별 줄로 나눠 보여 줍니다. 값은 바꾸지 않습니다.
function BusinessHours({ value }) {
  const days = value.split(' / ').map((day) => day.trim()).filter(Boolean)
  if (days.length <= 1) return value
  return <ul className="restaurant-hours">{days.map((day, index) => <li key={`${index}-${day}`}>{day}</li>)}</ul>
}

function AddressCopy({ address }) {
  const [feedback, setFeedback] = useState(null)

  async function copy() {
    try {
      // HTTP 접속·권한 거부 등으로 Clipboard API를 쓸 수 없으면 실패 안내를 보여 줍니다.
      if (!navigator.clipboard?.writeText) throw new Error('clipboard unavailable')
      await navigator.clipboard.writeText(address)
      setFeedback({ ok: true, message: '주소를 복사했어요.' })
    } catch {
      setFeedback({ ok: false, message: '주소를 복사하지 못했어요. 주소를 길게 누르거나 드래그해서 직접 복사해 주세요.' })
    }
  }

  return <>
    <button className="restaurant-button restaurant-copy" type="button" onClick={copy}>
      <svg aria-hidden="true" viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinejoin="round">
        <rect x="8" y="8" width="12" height="12" rx="2" /><path d="M16 8V6a2 2 0 0 0-2-2H6a2 2 0 0 0-2 2v8a2 2 0 0 0 2 2h2" />
      </svg>
      주소 복사
    </button>
    {feedback && <p className={feedback.ok ? 'restaurant-announcement' : 'restaurant-error'} role={feedback.ok ? 'status' : 'alert'}>{feedback.message}</p>}
  </>
}

export default function RestaurantDetail({ id }) {
  const { state } = useLocation()
  const backTo = state?.backTo ?? '/restaurants'
  const backLabel = backTo === '/' ? '홈' : backTo.startsWith('/mypage') ? '스크랩한 맛집' : '맛집 지도'
  const detail = useRestaurantQuery(useCallback((signal) => restaurantApi.detail(id, signal), [id]), { watchScraps: true })
  const [reviewChange, setReviewChange] = useState(null)
  const [lostDraft, setLostDraft] = useState(null)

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

  // 후기 저장 중 음식점이 비공개·삭제되면 상세를 다시 불러 안내 화면으로 바꾸되, 작성하던 내용은 남겨 둡니다.
  function handleRestaurantGone(draft) {
    if (draft?.content) setLostDraft(draft)
    detail.reload()
  }

  // 스크랩 변경 등으로 상세를 자동 재조회하다 404가 되어 후기 영역이 사라질 때도 작성 중이던 초안을 남겨 둡니다.
  // 이 상태는 이 가게의 상세 화면(key=id) 안에서만 유지되고, 서버나 브라우저 저장소에는 저장하지 않습니다.
  const keepDraft = useCallback((draft) => {
    if (draft) setLostDraft(draft)
  }, [])
  const clearRestoredDraft = useCallback(() => setLostDraft(null), [])

  const restaurant = reviewChange && reviewChange.base === detail.data
    ? { ...detail.data, ...reviewChange.values }
    : detail.data
  const unavailable = detail.error?.status === 404
  const info = restaurant ? [
    ['가격대', restaurant.price_range],
    ['추천 메뉴', restaurant.recommended_menu],
    ['영업시간', restaurant.business_hours && <BusinessHours value={restaurant.business_hours} />],
  ].filter(([, value]) => value) : []
  const mapUrl = restaurant?.kakao_place_url || restaurant?.map_search_url

  return <main className="restaurant-page restaurant-detail-page">
    <Link className="restaurant-back" to={backTo}>‹ {backLabel}</Link>
    {!restaurant || unavailable ? <>
      <RestaurantStatus error={unavailable ? null : detail.error} loading={detail.loading} onRetry={detail.reload}>
        현재 볼 수 없는 가게예요. 비공개로 바뀌었거나 정보 확인이 필요한 가게일 수 있어요.
      </RestaurantStatus>
      {unavailable && lostDraft && <section className="restaurant-panel restaurant-lost-draft" aria-labelledby="restaurant-lost-draft-title">
        <h2 id="restaurant-lost-draft-title">저장하지 못한 후기</h2>
        <p>가게를 지금 볼 수 없어 작성하던 후기를 저장하지 못했어요. 내용은 아래에 남겨 두었으니 필요하면 직접 복사해 두세요.</p>
        <blockquote>{lostDraft.rating ? <><span aria-hidden="true">★</span> {lostDraft.rating}점</> : '별점 미선택'}<br />{lostDraft.content}</blockquote>
      </section>}
    </> : <>
      {detail.error && <RestaurantStatus error={detail.error} onRetry={detail.reload} />}
      <div className="restaurant-detail-layout">
        <article className="restaurant-panel restaurant-detail-info">
          <div className="restaurant-detail-heading">
            <div>
              <RestaurantMeta restaurant={restaurant} />
              <h1>{restaurant.name}</h1>
              <RestaurantRating restaurant={restaurant} />
            </div>
            <RestaurantScrapButton restaurant={restaurant} fetchedAt={detail.fetchedAt} />
          </div>
          {info.length > 0
            ? <dl className="restaurant-info-list">
              {info.map(([label, value]) => <div key={label}><dt>{label}</dt><dd>{value}</dd></div>)}
            </dl>
            : <p className="restaurant-info-empty">가격대·추천 메뉴·영업시간 정보는 아직 없어요. 방문 전에 가게에 확인해 주세요.</p>}
        </article>

        {/* 위치 카드: 지도 오류는 이 카드 안에서만 안내하고 상세·후기·스크랩에는 영향을 주지 않습니다. */}
        <section className="restaurant-panel restaurant-location" aria-labelledby="restaurant-location-title">
          <h2 id="restaurant-location-title">위치</h2>
          <RestaurantMap restaurant={restaurant} mapUrl={mapUrl} />
          {restaurant.road_address
            ? <p className="restaurant-address">{restaurant.road_address}</p>
            : <p className="restaurant-info-empty">도로명 주소 정보가 없어요.</p>}
          <p className="restaurant-distance">교육장에서 직선거리 약 {restaurant.distance_m.toLocaleString('ko-KR')}m · 예상 도보 {restaurant.walk_minutes}분</p>
          <div className="restaurant-location-actions">
            {restaurant.road_address && <AddressCopy address={restaurant.road_address} />}
            {mapUrl && <a className="restaurant-button restaurant-primary restaurant-map-link" href={mapUrl} target="_blank" rel="noopener noreferrer">
              <span className="restaurant-map-link-text">{restaurant.kakao_place_url ? '카카오맵 후기 보러 가기' : '카카오맵에서 검색'}</span>
              <span className="restaurant-map-link-arrow" aria-hidden="true">↗</span>
              <span className="restaurant-sr-only">(새 창)</span>
            </a>}
          </div>
        </section>
      </div>
      <RestaurantReviews restaurant={restaurant} onChanged={refreshAfterReview} onRestaurantGone={handleRestaurantGone}
        onDraftLost={keepDraft} restoredDraft={lostDraft} onDraftRestored={clearRestoredDraft} />
      <RestaurantDataNotice collectedAt={restaurant.source_collected_at} detail />
    </>}
  </main>
}
