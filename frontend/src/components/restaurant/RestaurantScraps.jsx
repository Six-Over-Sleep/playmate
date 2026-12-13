import { useCallback, useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { restaurantApi } from '../../services/restaurantApi'
import { useRestaurantQuery, useRestaurantSession } from './RestaurantSession'
import { RestaurantMeta, RestaurantPagination, RestaurantRating, RestaurantScrapButton, RestaurantStatus } from './RestaurantUI'

const PAGE_SIZE = 10

export default function RestaurantScraps() {
  const [page, setPage] = useState(1)
  const { scraps } = useRestaurantSession()
  const request = useRestaurantQuery(useCallback(
    (signal) => restaurantApi.scraps({ page, page_size: PAGE_SIZE }, signal),
    [page],
  ))
  const total = request.data?.total
  useEffect(() => {
    if (total != null && page > Math.max(1, Math.ceil(total / PAGE_SIZE))) setPage(Math.max(1, Math.ceil(total / PAGE_SIZE)))
  }, [page, total])

  return <section className="pm-mypage-content-card restaurant-scrap-panel" aria-labelledby="mypage-restaurants">
    <div className="restaurant-section-heading"><h2 id="mypage-restaurants">스크랩한 맛집</h2></div>
    {!request.data || request.error ? <RestaurantStatus {...request} onRetry={request.reload} /> : <>
      {request.data.items.length ? <ul className="restaurant-scrap-list">
        {request.data.items.filter((item) => scraps[item.restaurant_id]?.saved !== false).map((item) => <li className="restaurant-card" key={item.restaurant_id}>
          {item.is_available
            ? <Link className="restaurant-card-link" to={`/restaurants/${item.restaurant_id}`} state={{ backTo: '/mypage?tab=restaurant-scraps' }}>
              <RestaurantMeta restaurant={item} />
              <h3>{item.name}</h3>
              <RestaurantRating restaurant={item} />
            </Link>
            : <div className="restaurant-card-link">
              <h3>{item.name}</h3>
              <p>현재 볼 수 없는 가게</p>
            </div>}
          <RestaurantScrapButton restaurant={{ ...item, scrapped_by_me: true }} onSaved={request.reload} />
        </li>)}
      </ul> : <RestaurantStatus>스크랩한 맛집이 아직 없어요.</RestaurantStatus>}
      <RestaurantPagination page={page} total={total} pageSize={PAGE_SIZE} onChange={setPage} label="스크랩한 맛집 페이지" />
    </>}
  </section>
}
