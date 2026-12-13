// 카카오맵 SDK 로더 (모임 지도·장소 검색·맛집 지도가 함께 사용)
//
// - 동시에 여러 곳에서 호출해도 하나의 로딩 작업(Promise)을 공유하고 script는 하나만 만듭니다.
// - script 다운로드부터 kakao.maps.load() 초기화 콜백까지 전체를 하나의 시간 제한(SDK_TIMEOUT_MS)으로 묶습니다.
// - 실패·시간 초과하면 그 시도의 이벤트 리스너를 모두 떼고, 실패한 script는 문서에서 제거한 뒤 Promise를 reject합니다.
//   이후 호출(사용자 재시도·화면 재진입)에서만 새 시도를 시작하며, 자동으로 재시도하지 않습니다.
// - 이전 시도에서 늦게 도착한 load/error/초기화 콜백은 그 시도 안에서만 처리되어 새 시도의 상태를 바꾸지 않습니다.
// - 이미 준비된 SDK는 다시 불러오지 않습니다. 전역 kakao 객체는 지우지 않습니다(안전한 복구가 보장되지 않음).
//   SDK 스크립트는 받았지만 초기화가 끝나지 않는 경우(예: 등록되지 않은 도메인)는 새로고침 안내로 마무리합니다.

export const KAKAO_SDK_TIMEOUT_MS = 10000
const SCRIPT_SELECTOR = 'script[data-kakao-map-sdk="true"]'
const LOAD_ERROR_MESSAGE = '카카오맵 SDK를 불러오지 못했어요.'
const TIMEOUT_MESSAGE = '카카오맵 SDK 응답이 늦어 불러오지 못했어요. 잠시 후 다시 시도하거나 페이지를 새로고침해 주세요.'

function sdkError(message, code) {
  return Object.assign(new Error(message), { code })
}

function isSdkReady(win) {
  return Boolean(win.kakao?.maps?.services && win.kakao.maps.LatLng)
}

/**
 * 테스트에서 window·document·시간 제한을 바꿔 끼울 수 있도록 만든 로더 생성 함수입니다.
 * 화면 코드는 아래 loadKakaoMaps()만 사용합니다.
 */
export function createKakaoSdkLoader({
  getAppKey,
  getWindow = () => globalThis.window,
  getDocument = () => globalThis.document,
  timeoutMs = KAKAO_SDK_TIMEOUT_MS,
} = {}) {
  let inFlight = null

  function attempt(win, doc, appKey) {
    return new Promise((resolve, reject) => {
      let settled = false
      let watched = null
      let timer = null

      function cleanup() {
        win.clearTimeout(timer)
        if (watched) {
          watched.removeEventListener('load', onScriptLoad)
          watched.removeEventListener('error', onScriptError)
          watched = null
        }
      }

      function fail(error, script) {
        if (settled) return
        settled = true
        cleanup()
        // 내려받지 못한 script만 제거합니다. 이미 실행된 SDK(window.kakao.maps)가 있으면 그대로 둡니다.
        if (script && !win.kakao?.maps) script.remove()
        reject(error)
      }

      function succeed() {
        if (settled) return
        if (!isSdkReady(win)) {
          fail(sdkError(LOAD_ERROR_MESSAGE, 'INIT'))
          return
        }
        settled = true
        cleanup()
        resolve(win.kakao)
      }

      function initialize(script) {
        if (settled) return
        if (typeof win.kakao?.maps?.load !== 'function') {
          fail(sdkError(LOAD_ERROR_MESSAGE, 'LOAD'), script)
          return
        }
        try {
          win.kakao.maps.load(succeed)
        } catch {
          fail(sdkError(LOAD_ERROR_MESSAGE, 'INIT'))
        }
      }

      function onScriptLoad() {
        const script = watched
        cleanupListenersOnly()
        initialize(script)
      }

      function onScriptError() {
        fail(sdkError(LOAD_ERROR_MESSAGE, 'LOAD'), watched)
      }

      function cleanupListenersOnly() {
        if (!watched) return
        watched.removeEventListener('load', onScriptLoad)
        watched.removeEventListener('error', onScriptError)
      }

      function watch(script) {
        watched = script
        script.addEventListener('load', onScriptLoad, { once: true })
        script.addEventListener('error', onScriptError, { once: true })
      }

      // 시간 초과 시 아직 내려받는 중인 script는 지우지 않습니다. 지워도 브라우저가 늦게 실행할 수 있어 SDK가 두 번 실행될 수 있으므로,
      // 다음 시도가 같은 script를 다시 기다리게 합니다.
      timer = win.setTimeout(() => fail(sdkError(TIMEOUT_MESSAGE, 'TIMEOUT'), null), timeoutMs)

      // 1) SDK 스크립트가 이미 실행됐으면(이전 시도·다른 화면) 새 script 없이 초기화만 합니다.
      if (typeof win.kakao?.maps?.load === 'function') {
        initialize(null)
        return
      }

      // 2) 아직 내려받는 중인 script가 있으면 그것을 기다립니다. 이미 실패해 끝난 script는 제거하고 새로 만듭니다.
      const existing = doc.querySelector(SCRIPT_SELECTOR)
      if (existing && existing.dataset.kakaoMapSdkState === 'loading') {
        watch(existing)
        return
      }
      existing?.remove()

      // 3) 새 script를 만듭니다. 상태 표시용 리스너는 시도와 관계없이 script 자체의 상태만 기록합니다.
      const script = doc.createElement('script')
      script.dataset.kakaoMapSdk = 'true'
      script.dataset.kakaoMapSdkState = 'loading'
      script.async = true
      script.src =
        `https://dapi.kakao.com/v2/maps/sdk.js?appkey=${appKey}` +
        '&autoload=false&libraries=services'
      script.addEventListener('load', () => { script.dataset.kakaoMapSdkState = 'loaded' }, { once: true })
      script.addEventListener('error', () => { script.dataset.kakaoMapSdkState = 'error' }, { once: true })
      watch(script)
      doc.head.appendChild(script)
    })
  }

  return function loadKakaoMaps() {
    // 이미 준비된 SDK는 키 확인이나 재로딩 없이 그대로 사용합니다.
    const win = getWindow()
    if (isSdkReady(win)) return Promise.resolve(win.kakao)
    if (inFlight) return inFlight

    const appKey = getAppKey()
    if (!appKey) {
      return Promise.reject(sdkError('VITE_KAKAO_MAP_KEY가 설정되지 않았어요.', 'NO_KEY'))
    }

    const current = attempt(win, getDocument(), appKey)
    inFlight = current
    // 성공·실패와 관계없이 끝나면 공유 상태를 비웁니다. 성공 후에는 isSdkReady()로 바로 반환하고,
    // 실패 후에는 다음 호출에서 새 시도를 시작합니다(자동 재시도 없음).
    const release = () => {
      if (inFlight === current) inFlight = null
    }
    current.then(release, release)
    return current
  }
}

export const loadKakaoMaps = createKakaoSdkLoader({
  getAppKey: () => import.meta.env.VITE_KAKAO_MAP_KEY,
})

export function createKakaoMap({ kakao, container, latitude, longitude }) {
  const hasPosition =
    latitude !== '' && latitude != null && longitude !== '' && longitude != null

  const center = hasPosition
    ? new kakao.maps.LatLng(Number(latitude), Number(longitude))
    : new kakao.maps.LatLng(37.5665, 126.978)

  return new kakao.maps.Map(container, {
    center,
    level: hasPosition ? 3 : 7,
  })
}

export function moveKakaoMapToPlace({
  kakao,
  map,
  marker,
  latitude,
  longitude,
}) {
  if (!map) {
    return marker
  }

  const position = new kakao.maps.LatLng(Number(latitude), Number(longitude))

  map.setCenter(position)
  map.setLevel(3)

  if (marker) {
    marker.setMap(null)
  }

  return new kakao.maps.Marker({
    map,
    position,
  })
}

export async function searchKakaoPlaces(keyword) {
  const kakao = await loadKakaoMaps()

  return new Promise((resolve, reject) => {
    const places = new kakao.maps.services.Places()

    places.keywordSearch(keyword, (data, status) => {
      if (status === kakao.maps.services.Status.OK) {
        resolve(data)
        return
      }

      if (status === kakao.maps.services.Status.ZERO_RESULT) {
        resolve([])
        return
      }

      reject(new Error('장소 검색 중 오류가 발생했어요.'))
    })
  })
}
