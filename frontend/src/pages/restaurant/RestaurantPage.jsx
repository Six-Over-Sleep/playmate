import { Link, useLocation } from 'react-router-dom'
import RestaurantDetail from './RestaurantDetail'
import RestaurantList from './RestaurantList'

export default function RestaurantPage() {
  const { pathname } = useLocation()
  if (/^\/restaurants\/?$/.test(pathname)) return <RestaurantList />

  const id = pathname.match(/^\/restaurants\/([1-9]\d*)\/?$/)?.[1]
  if (id && Number.isSafeInteger(Number(id))) return <RestaurantDetail key={id} id={id} />

  return <main className="restaurant-page">
    <p className="restaurant-status">현재 볼 수 없는 가게예요.</p>
    <Link className="restaurant-back" to="/restaurants">‹ 맛집 목록</Link>
  </main>
}
