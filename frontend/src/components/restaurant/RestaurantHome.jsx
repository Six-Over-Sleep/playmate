import { useCallback } from 'react'
import { Link } from 'react-router-dom'
import { restaurantApi } from '../../services/restaurantApi'
import RestaurantMap from './RestaurantMap'
import { useRestaurantQuery } from './RestaurantSession'
import { RestaurantCategoryIcon, RestaurantStatus } from './RestaurantUI'

export default function RestaurantHome() {
  const request = useRestaurantQuery(useCallback((signal) => restaurantApi.list({
    sort: 'distance', page: 1, page_size: 4,
  }, signal), []))
  return <section className="home-community-panel restaurant-home" aria-labelledby="home-restaurants">
    <header className="home-panel-title">
      <h2 id="home-restaurants"><RestaurantCategoryIcon code="WESTERN" />맛집 지도</h2>
      <Link className="restaurant-home-more" to="/restaurants" aria-label="맛집 지도 전체 보기">더보기 <span aria-hidden="true">›</span></Link>
    </header>
    <div className="restaurant-home-map-body">
      <RestaurantMap restaurants={request.data?.items} backTo="/" />
      {request.data?.items.length ? <ul className="restaurant-home-places" aria-label="교육장에서 가까운 가게">
        {request.data.items.map((restaurant) => <li key={restaurant.restaurant_id}>
          <Link to={`/restaurants/${restaurant.restaurant_id}`} state={{ backTo: '/' }}>
            {restaurant.name} <span>도보 {restaurant.walk_minutes}분</span>
          </Link>
        </li>)}
      </ul> : <RestaurantStatus {...request} onRetry={request.reload}>등록된 가게가 아직 없어요.</RestaurantStatus>}
    </div>
  </section>
}
