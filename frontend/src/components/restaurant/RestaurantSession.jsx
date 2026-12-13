import { createContext, useContext, useEffect, useRef, useState } from 'react'
import { restaurantApi } from '../../services/restaurantApi'

const RestaurantContext = createContext(null)

export function RestaurantSession({ onUnauthorized, children }) {
  const [scraps, setScraps] = useState({})
  const pending = useRef(new Set())

  async function setScrap(id, saved) {
    if (pending.current.has(id)) return null
    pending.current.add(id)
    setScraps((previous) => ({ ...previous, [id]: { ...previous[id], pending: true } }))
    try {
      const result = await restaurantApi.setScrap(id, saved)
      setScraps((previous) => ({ ...previous, [id]: { saved: result.scrapped_by_me, pending: false } }))
      return result
    } catch (error) {
      setScraps((previous) => ({ ...previous, [id]: { ...previous[id], pending: false } }))
      if (error.status === 401) onUnauthorized()
      throw error
    } finally {
      pending.current.delete(id)
    }
  }

  return (
    <RestaurantContext.Provider value={{ onUnauthorized, scraps, setScrap }}>
      {children}
    </RestaurantContext.Provider>
  )
}

export function useRestaurantSession() {
  return useContext(RestaurantContext)
}

export function useRestaurantQuery(load) {
  const { onUnauthorized } = useRestaurantSession()
  const [attempt, setAttempt] = useState(0)
  const [result, setResult] = useState(null)
  useEffect(() => {
    const controller = new AbortController()
    load(controller.signal).then(
      (data) => {
        if (!controller.signal.aborted) setResult({ load, attempt, data, error: null })
      },
      (error) => {
        if (controller.signal.aborted) return
        if (error.status === 401) onUnauthorized()
        setResult((previous) => ({ load, attempt, data: previous?.load === load ? previous.data : null, error }))
      },
    )
    return () => controller.abort()
  }, [load, attempt, onUnauthorized])

  const current = result?.load === load ? result : null
  const loading = current?.attempt !== attempt
  return {
    data: current?.data ?? null,
    error: loading ? null : current?.error,
    loading,
    reload: () => setAttempt((previous) => previous + 1),
  }
}
