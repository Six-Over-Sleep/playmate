import { useCallback, useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { restaurantApi } from '../../services/restaurantApi'
import { useRestaurantQuery, useRestaurantSession } from './RestaurantSession'
import { scrapSavedFor } from './restaurantScrapSync'
import { RestaurantMeta, RestaurantPagination, RestaurantRating, RestaurantScrapButton, RestaurantStatus } from './RestaurantUI'

const PAGE_SIZE = 10

export default function RestaurantScraps() {
  const [page, setPage] = useState(1)
  const { scraps } = useRestaurantSession()
  const request = useRestaurantQuery(useCallback(
    (signal) => restaurantApi.scraps({ page, page_size: PAGE_SIZE }, signal),
    [page],
  ), { watchScraps: true })
  const total = request.data?.total
  // 이 탭에서 취소한 직후에는 재조회 전이라도 목록에서 먼저 숨깁니다. 취소 이후에 시작된 조회 결과는 서버 값을 그대로 보여 주므로
  // 다른 탭에서 다시 스크랩한 가게가 숨겨진 채로 남지 않습니다. 다 숨겨지면 빈 상태 또는 불러오는 중을 보여 줍니다.
  const visible = request.data?.items.filter((item) => scrapSavedFor(scraps, item.restaurant_id, true, request.fetchedAt)) ?? []
  useEffect(() => {
    if (total != null && page > Math.max(1, Math.ceil(total / PAGE_SIZE))) setPage(Math.max(1, Math.ceil(total / PAGE_SIZE)))
  }, [page, total])

  return <section className="pm-mypage-content-card restaurant-scrap-panel" aria-labelledby="mypage-restaurants">
    <div className="restaurant-section-heading"><h2 id="mypage-restaurants">스크랩한 맛집</h2></div>
    {!request.data || request.error ? <RestaurantStatus {...request} onRetry={request.reload} /> : <>
      {visible.length ? <ul className="restaurant-scrap-list">
        {visible.map((item) => <li className={`restaurant-card${item.is_available ? '' : ' restaurant-card--unavailable'}`} key={item.restaurant_id}>
          {item.is_available
            ? <Link className="restaurant-card-link" to={`/restaurants/${item.restaurant_id}`} state={{ backTo: '/mypage?tab=restaurant-scraps' }}>
              <RestaurantMeta restaurant={item} />
              <h3>{item.name}</h3>
              <RestaurantRating restaurant={item} />
            </Link>
            : <div className="restaurant-card-link">
              <span className="restaurant-unavailable-badge">현재 볼 수 없는 가게</span>
              <h3>{item.name}</h3>
              <p>비공개로 바뀌었거나 정보 확인이 필요한 가게예요. 스크랩 취소만 할 수 있어요.</p>
            </div>}
          <RestaurantScrapButton restaurant={{ ...item, scrapped_by_me: true }} fetchedAt={request.fetchedAt} onSaved={request.reload} />
        </li>)}
      </ul> : request.loading
        ? <RestaurantStatus loading />
        : <div className="restaurant-empty" role="status">
          <strong>스크랩한 맛집이 아직 없어요</strong>
          <p>맛집 목록에서 마음에 드는 가게를 스크랩해 두면 여기서 모아 볼 수 있어요.</p>
          <Link className="restaurant-button restaurant-primary" to="/restaurants">맛집 둘러보기</Link>
        </div>}
      <RestaurantPagination page={page} total={total} pageSize={PAGE_SIZE} onChange={setPage} label="스크랩한 맛집 페이지" />
    </>}
  </section>
}
