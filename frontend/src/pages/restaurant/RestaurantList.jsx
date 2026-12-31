import PliSpot from '../../components/event/PliSpot'
import { useCallback, useEffect, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import {
  RestaurantCategoryIcon, RestaurantDataNotice, RestaurantMeta, RestaurantPagination, RestaurantRating, RestaurantScrapButton, RestaurantStatus,
} from '../../components/restaurant/RestaurantUI'
import RestaurantMap from '../../components/restaurant/RestaurantMap'
import { useRestaurantQuery } from '../../components/restaurant/RestaurantSession'
import { restaurantApi } from '../../services/restaurantApi'

const PAGE_SIZE = 20
const SORTS = { distance: '거리순', rating: '평점순', reviews: '후기순' }
const CATEGORIES = new Set(['KOREAN', 'CHINESE', 'JAPANESE', 'WESTERN', 'SNACK', 'CAFE', 'GROUP_DINING', 'ETC'])

function SearchForm({ query, onSearch }) {
  const [draft, setDraft] = useState(query)
  return <form className="restaurant-search" role="search" onSubmit={(event) => {
    event.preventDefault()
    onSearch(draft.trim())
  }}>
    <label htmlFor="restaurant-search">가게명 검색</label>
    <div className="restaurant-search-box">
      <svg className="restaurant-search-icon" viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" strokeWidth="2"
        strokeLinecap="round" aria-hidden="true" focusable="false"><circle cx="11" cy="11" r="7" /><path d="m20 20-3.5-3.5" /></svg>
      <input id="restaurant-search" type="search" value={draft} onChange={(event) => setDraft(event.target.value)} maxLength={50} placeholder="가게명을 입력하세요" />
      <button className="restaurant-button restaurant-primary restaurant-search-submit" type="submit">검색</button>
    </div>
  </form>
}

export default function RestaurantList() {
  const [params, setParams] = useSearchParams()
  const query = (params.get('q') ?? '').trim().slice(0, 50)
  const category = CATEGORIES.has(params.get('category')) ? params.get('category') : ''
  const requestedSort = params.get('sort')
  const sort = Object.hasOwn(SORTS, requestedSort) ? requestedSort : 'distance'
  const requestedPage = Number(params.get('page'))
  const page = Number.isSafeInteger(requestedPage) && requestedPage > 0 ? requestedPage : 1
  const list = useRestaurantQuery(useCallback((signal) => restaurantApi.list({
    q: query, category, sort, page, page_size: PAGE_SIZE,
  }, signal), [query, category, sort, page]), { watchScraps: true })
  const categories = useRestaurantQuery(restaurantApi.categories)
  // URLSearchParams.size는 구형 브라우저에 없어 문자열로 판단합니다.
  const queryString = params.toString()
  const listPath = `/restaurants${queryString ? `?${queryString}` : ''}`

  function changeFilters(changes) {
    const next = { q: query, category, sort, page: 1, ...changes }
    const search = new URLSearchParams()
    if (next.q) search.set('q', next.q)
    if (next.category) search.set('category', next.category)
    if (next.sort !== 'distance') search.set('sort', next.sort)
    if (next.page > 1) search.set('page', next.page)
    setParams(search)
  }

  const total = list.data?.total
  useEffect(() => {
    if (total == null) return
    const last = Math.max(1, Math.ceil(total / PAGE_SIZE))
    if (page <= last) return
    const next = new URLSearchParams(params)
    if (last === 1) next.delete('page')
    else next.set('page', last)
    setParams(next, { replace: true })
  }, [page, params, setParams, total])

  return <main className="restaurant-page restaurant-explore-page">
    <header className="restaurant-page-header">
      <h1>맛집</h1>
      <p>교육장 근처 음식점을 지도에서 찾아보세요.</p>
    </header>

    <div className="restaurant-explore-layout">
      <section className="restaurant-panel restaurant-browse-map" aria-label="교육장 주변 맛집 지도">
        <RestaurantMap restaurants={list.error ? undefined : list.data?.items} backTo={listPath} />
      </section>

      <aside className="restaurant-panel restaurant-explore-sidebar" aria-labelledby="restaurant-explore-title">
        <div className="restaurant-explore-heading">
          <h2 id="restaurant-explore-title">가게 찾기</h2>
          {list.data && !list.error && <span role="status">{total.toLocaleString('ko-KR')}곳</span>}
        </div>
        <div className="restaurant-explore-filters" role="group" aria-label="맛집 검색 및 필터">
          <SearchForm key={query} query={query} onSearch={(q) => changeFilters({ q })} />
          <div className="restaurant-categories" role="group" aria-label="음식 종류">
            <button type="button" aria-pressed={!category} onClick={() => changeFilters({ category: '' })}>
              <RestaurantCategoryIcon code="ALL" />전체
            </button>
            {categories.data?.items.map((item) => <button
              key={item.category_code}
              type="button"
              aria-pressed={category === item.category_code}
              onClick={() => changeFilters({ category: item.category_code })}
            ><RestaurantCategoryIcon code={item.category_code} />{item.category_name}</button>)}
          </div>
          {categories.error && <RestaurantStatus error={categories.error} onRetry={categories.reload} />}
          <label className="restaurant-sort restaurant-explore-sort">
            <span>정렬</span>
            <select value={sort} onChange={(event) => changeFilters({ sort: event.target.value })}>
              {Object.entries(SORTS).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
            </select>
          </label>
        </div>

        {!list.data || list.error ? <RestaurantStatus {...list} onRetry={list.reload} /> : <>
          {list.data.items.length ? <ul className="restaurant-explore-results" aria-label="맛집 검색 결과">
            {list.data.items.map((restaurant) => <li key={restaurant.restaurant_id}>
              <Link to={`/restaurants/${restaurant.restaurant_id}`} state={{ backTo: listPath }} className="restaurant-card-link">
                <h3>{restaurant.name}</h3>
                <RestaurantMeta restaurant={restaurant} />
                <RestaurantRating restaurant={restaurant} />
                {restaurant.road_address && <p>{restaurant.road_address}</p>}
              </Link>
              <RestaurantScrapButton restaurant={restaurant} fetchedAt={list.fetchedAt} />
            </li>)}
          </ul> : <RestaurantStatus>{query || category ? '조건에 맞는 가게가 없어요.' : '등록된 가게가 아직 없어요.'}</RestaurantStatus>}
          <div className="pli-relative-anchor"><RestaurantPagination page={page} total={total} pageSize={PAGE_SIZE} onChange={(next) => changeFilters({ page: next })} label="맛집 목록 페이지" /><PliSpot spot="restaurant-list" placement="restaurant" /></div>
        </>}
      </aside>
    </div>

    <RestaurantDataNotice />
  </main>
}
