import { createContext, useContext, useEffect, useRef, useState, useSyncExternalStore } from 'react'
import { restaurantApi } from '../../services/restaurantApi'
import { createScrapSync } from './restaurantScrapSync'

const RestaurantContext = createContext(null)

// 회원이 바뀌면 App이 key로 이 컴포넌트를 새로 만들어, 이전 회원의 스크랩 상태·채널·지연 응답이 새 회원에게 섞이지 않습니다.
export function RestaurantSession({ memberId, onUnauthorized, children }) {
  const unauthorized = useRef(onUnauthorized)
  useEffect(() => {
    unauthorized.current = onUnauthorized
  }, [onUnauthorized])
  const [sync] = useState(() => createScrapSync({
    memberId,
    api: restaurantApi,
    onUnauthorized: () => unauthorized.current?.(),
  }))
  // 같은 회원의 다른 탭에서 온 변경 알림을 받는 채널을 열고, 언마운트·회원 전환 시 닫습니다.
  useEffect(() => sync.connect(), [sync])
  const scraps = useSyncExternalStore(sync.subscribe, sync.getSnapshot)

  return (
    <RestaurantContext.Provider value={{ onUnauthorized, scraps, setScrap: sync.setScrap, beginRead: sync.beginRead }}>
      {children}
    </RestaurantContext.Provider>
  )
}

export function useRestaurantSession() {
  return useContext(RestaurantContext)
}

/**
 * 맛집 API 조회 훅. watchScraps가 true면 다른 탭의 스크랩 변경 알림(revision)마다 다시 조회합니다.
 * fetchedAt은 이 결과를 가져온 조회가 시작된 논리 시각으로, 스크랩 표시 우선순위 판단에 씁니다.
 */
export function useRestaurantQuery(load, { watchScraps = false } = {}) {
  const { onUnauthorized, scraps, beginRead } = useRestaurantSession()
  const revision = watchScraps ? scraps.revision : 0
  const [attempt, setAttempt] = useState(0)
  const [result, setResult] = useState(null)
  useEffect(() => {
    const controller = new AbortController()
    const fetchedAt = beginRead()
    load(controller.signal).then(
      (data) => {
        if (!controller.signal.aborted) setResult({ load, attempt, revision, data, fetchedAt, error: null })
      },
      (error) => {
        if (controller.signal.aborted) return
        if (error.status === 401) onUnauthorized()
        setResult((previous) => {
          const keep = previous?.load === load
          return { load, attempt, revision, data: keep ? previous.data : null, fetchedAt: keep ? previous.fetchedAt : 0, error }
        })
      },
    )
    // 새 조회가 시작되면 이전 조회는 취소되어, 늦게 도착한 오래된 응답이 화면을 덮지 않습니다.
    return () => controller.abort()
  }, [load, attempt, revision, onUnauthorized, beginRead])

  const current = result?.load === load ? result : null
  const loading = current?.attempt !== attempt || current?.revision !== revision
  return {
    data: current?.data ?? null,
    error: loading ? null : current?.error,
    loading,
    fetchedAt: current?.fetchedAt ?? 0,
    reload: () => setAttempt((previous) => previous + 1),
  }
}
