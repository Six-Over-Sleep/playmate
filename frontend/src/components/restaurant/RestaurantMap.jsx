import { useEffect, useRef, useState } from 'react'
import { loadKakaoMaps } from '../../utils/kakaoMap'

// 교육장 건물 대표 좌표입니다. 출입구의 정확한 위치가 아닙니다.
const CAMPUS = { latitude: 37.4682826508417, longitude: 126.886200814697 }
// 숫자가 작을수록 확대됩니다. 두 위치가 같거나 매우 가까워도 이 레벨보다 확대하지 않습니다.
const MIN_LEVEL = 3

// 가게 마커와 범례가 같은 모양·색을 쓰도록 한 곳에서 정의합니다. 교육장(파란 원)과 구분되는 빨간 핀입니다.
const PLACE_COLOR = '#e2483d'
const PIN_WIDTH = 28
const PIN_HEIGHT = 38
const PIN_PATH = 'M14 1C6.8 1 1 6.7 1 13.8c0 9.4 11.2 21.6 12.2 22.7a1.1 1.1 0 0 0 1.6 0C15.8 35.4 27 23.2 27 13.8 27 6.7 21.2 1 14 1z'
const PIN_SVG = `<svg xmlns="http://www.w3.org/2000/svg" width="${PIN_WIDTH}" height="${PIN_HEIGHT}" viewBox="0 0 ${PIN_WIDTH} ${PIN_HEIGHT}">`
  + `<path d="${PIN_PATH}" fill="${PLACE_COLOR}" stroke="#fff" stroke-width="2"/><circle cx="14" cy="14" r="4.5" fill="#fff"/></svg>`
const PIN_SRC = `data:image/svg+xml;charset=utf-8,${encodeURIComponent(PIN_SVG)}`

function PlacePinIcon() {
  return <svg className="restaurant-map-legend-place" viewBox={`0 0 ${PIN_WIDTH} ${PIN_HEIGHT}`} aria-hidden="true" focusable="false">
    <path d={PIN_PATH} fill={PLACE_COLOR} stroke="#fff" strokeWidth="2" />
    <circle cx="14" cy="14" r="4.5" fill="#fff" />
  </svg>
}

function validPosition(latitude, longitude) {
  // 서비스 대상(대한민국) 범위를 벗어나거나 숫자가 아닌 좌표는 지도에 그리지 않습니다.
  return typeof latitude === 'number' && typeof longitude === 'number'
    && Number.isFinite(latitude) && Number.isFinite(longitude)
    && latitude >= 33 && latitude <= 39 && longitude >= 124 && longitude <= 132
}

// 가게명은 textContent로만 넣어 HTML로 해석되지 않게 합니다.
function overlayElement(className, text) {
  const element = document.createElement('div')
  element.className = className
  if (text) element.textContent = text
  return element
}

function drawMap(kakao, container, place) {
  const campus = new kakao.maps.LatLng(CAMPUS.latitude, CAMPUS.longitude)
  const target = new kakao.maps.LatLng(place.latitude, place.longitude)
  const map = new kakao.maps.Map(container, { center: campus, level: MIN_LEVEL, scrollwheel: false })
  map.addControl(new kakao.maps.ZoomControl(), kakao.maps.ControlPosition.RIGHT)

  // 교육장: 파란 원형 표시 + 아래쪽 이름표, 가게: 빨간 핀 마커(범례와 동일) + 위쪽 이름표.
  // 같은 건물이라 좌표가 겹쳐도 이름표가 위아래로 나뉘어 둘 다 읽을 수 있습니다.
  const pinImage = new kakao.maps.MarkerImage(
    PIN_SRC,
    new kakao.maps.Size(PIN_WIDTH, PIN_HEIGHT),
    { offset: new kakao.maps.Point(PIN_WIDTH / 2, PIN_HEIGHT) },
  )
  const items = [
    new kakao.maps.CustomOverlay({ map, position: campus, content: overlayElement('restaurant-map-campus-dot'), xAnchor: 0.5, yAnchor: 0.5, zIndex: 1 }),
    new kakao.maps.CustomOverlay({ map, position: campus, content: overlayElement('restaurant-map-label restaurant-map-label--campus', '교육장 (건물 대표 위치)'), xAnchor: 0.5, yAnchor: 0, zIndex: 2 }),
    new kakao.maps.Marker({ map, position: target, title: place.name, image: pinImage, zIndex: 3 }),
    new kakao.maps.CustomOverlay({ map, position: target, content: overlayElement('restaurant-map-label restaurant-map-label--place', place.name), xAnchor: 0.5, yAnchor: 1, zIndex: 4 }),
  ]

  function fit() {
    map.relayout()
    const bounds = new kakao.maps.LatLngBounds()
    bounds.extend(campus)
    bounds.extend(target)
    // 위쪽은 가게 마커·이름표, 아래쪽은 교육장 이름표가 잘리지 않도록 여백을 둡니다.
    map.setBounds(bounds, 64, 48, 44, 48)
    if (map.getLevel() < MIN_LEVEL) {
      map.setLevel(MIN_LEVEL)
      map.setCenter(new kakao.maps.LatLng((CAMPUS.latitude + place.latitude) / 2, (CAMPUS.longitude + place.longitude) / 2))
    }
  }
  fit()

  // 카드 너비가 바뀌면(창 크기 변경·회전) 지도를 다시 배치합니다. 높이만 바뀌는 경우는 무시합니다.
  let frame = 0
  let lastWidth = container.clientWidth
  const onResize = () => {
    const width = container.clientWidth
    if (!width || width === lastWidth) return
    lastWidth = width
    window.cancelAnimationFrame(frame)
    frame = window.requestAnimationFrame(() => {
      // 크기 변경 후 재배치 실패는 지도를 이전 배치로 두고 넘어갑니다(전역 오류로 번지지 않게).
      try { fit() } catch { /* 이전 배치 유지 */ }
    })
  }
  const observer = typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(onResize)
  if (observer) observer.observe(container)
  else window.addEventListener('resize', onResize)

  return () => {
    window.cancelAnimationFrame(frame)
    if (observer) observer.disconnect()
    else window.removeEventListener('resize', onResize)
    items.forEach((item) => item.setMap(null))
    container.replaceChildren()
  }
}

const MESSAGES = {
  NO_KEY: '지도 키가 설정되지 않아 지도를 표시하지 않아요.',
  INVALID: '가게 좌표 정보가 올바르지 않아 지도를 표시할 수 없어요.',
  INIT: '지도를 표시하는 중 문제가 생겼어요.',
  LOAD: '지도를 불러오지 못했어요.',
}

export default function RestaurantMap({ restaurant, mapUrl }) {
  const containerRef = useRef(null)
  const { name, latitude, longitude } = restaurant
  const valid = validPosition(latitude, longitude)
  const key = `${latitude},${longitude},${name}`
  const [result, setResult] = useState(null)

  useEffect(() => {
    if (!valid || !containerRef.current) return undefined
    const container = containerRef.current
    let cancelled = false
    let cleanupMap = null

    // 공통 로더가 동시 요청 공유·시간 제한·실패 정리를 맡습니다. 실패해도 다른 가게로 이동하거나 다시 들어오면 한 번 더 시도합니다.
    loadKakaoMaps().then(
      (kakao) => {
        if (cancelled) return
        try {
          cleanupMap = drawMap(kakao, container, { name, latitude, longitude })
          setResult({ key, status: 'ready' })
        } catch {
          container.replaceChildren()
          setResult({ key, status: 'error', code: 'INIT' })
        }
      },
      (error) => {
        if (!cancelled) setResult({ key, status: 'error', code: error.code === 'NO_KEY' ? 'NO_KEY' : 'LOAD' })
      },
    )

    // StrictMode 재실행·언마운트·다른 가게 이동 시 이전 마커·관찰자를 모두 정리합니다.
    return () => {
      cancelled = true
      cleanupMap?.()
    }
  }, [valid, key, name, latitude, longitude])

  const current = result?.key === key ? result : null
  const status = !valid ? 'error' : current?.status ?? 'loading'
  const code = !valid ? 'INVALID' : current?.code

  return <figure className="restaurant-map" aria-label={`교육장과 ${name} 위치 지도`}>
    <div className="restaurant-map-frame">
      <div ref={containerRef} className="restaurant-map-canvas" hidden={status === 'error'} />
      {status === 'loading' && <p className="restaurant-map-status" role="status">지도를 불러오는 중…</p>}
      {status === 'error' && <div className="restaurant-map-fallback" role="status">
        <p>{MESSAGES[code] ?? MESSAGES.LOAD}</p>
        {mapUrl && <a href={mapUrl} target="_blank" rel="noopener noreferrer">
          카카오맵에서 검색 <span aria-hidden="true">↗</span><span className="restaurant-sr-only">(새 창)</span>
        </a>}
      </div>}
    </div>
    {status !== 'error' && <figcaption className="restaurant-map-legend">
      <span><i className="restaurant-map-legend-campus" aria-hidden="true" />교육장 (건물 대표 위치)</span>
      <span><PlacePinIcon />{name}</span>
      <small>공공데이터 좌표 기준이라 같은 건물의 가게는 위치가 겹쳐 보일 수 있어요.</small>
    </figcaption>}
  </figure>
}
