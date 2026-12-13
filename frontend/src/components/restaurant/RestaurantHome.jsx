import { useCallback } from 'react'
import { Link } from 'react-router-dom'
import { restaurantApi } from '../../services/restaurantApi'
import { useRestaurantQuery } from './RestaurantSession'
import { RestaurantMeta, RestaurantRating, RestaurantStatus } from './RestaurantUI'

export default function RestaurantHome() {
  const request = useRestaurantQuery(useCallback((signal) => restaurantApi.list({
    sort: 'distance', page: 1, page_size: 4,
  }, signal), []))
  return <section className="home-community-panel restaurant-home" aria-labelledby="home-restaurants">
    <div className="home-panel-title">
      <h2 id="home-restaurants">교육장 주변 맛집</h2>
      <Link to="/restaurants">전체 보기 <span aria-hidden="true">›</span></Link>
    </div>
    {request.data?.items.length ? <ul className="restaurant-home-grid">
      {request.data.items.map((restaurant) => <li key={restaurant.restaurant_id}>
        <Link to={`/restaurants/${restaurant.restaurant_id}`}>
          <RestaurantMeta restaurant={restaurant} />
          <strong>{restaurant.name}</strong>
          <RestaurantRating restaurant={restaurant} />
        </Link>
      </li>)}
    </ul> : <RestaurantStatus {...request} onRetry={request.reload}>등록된 가게가 아직 없어요.</RestaurantStatus>}
  </section>
}
