import { useEffect, useRef, useState } from 'react'
import { messageApi } from '../services/messageApi'
import { createThrottledLoader, onUnreadCount, onUnreadRefresh } from '../utils/messages'

// 페이지 이동마다 조회하지 않는다. 다음 경우에만 서버 값을 확인한다.
// - 로그인 회원이 정해졌을 때(헤더 최초 표시·계정 변경)
// - 창으로 돌아왔을 때(포커스·탭 표시) — 단, 마지막 조회 후 1분이 지났을 때만
// - 화면이 보이는 동안 5분마다 한 번(짧은 polling 금지)
// - 쪽지함 화면이 명시적으로 요청할 때(requestUnreadRefresh)
// 읽음 처리 응답에 포함된 전체 미읽음 수(total_unread_count·capped)는 추가 조회 없이 바로 반영한다.
// 열린 대화방의 새 메시지 확인(polling)은 대화방 화면이 따로 한다(헤더는 짧은 주기로 조회하지 않음).
const FOCUS_MIN_INTERVAL_MS = 60_000
const POLL_INTERVAL_MS = 5 * 60_000

export default function useUnreadMessageCount(memberId) {
  const [state, setState] = useState({ count: 0, capped: false })
  const activeMember = useRef(memberId)

  useEffect(() => {
    activeMember.current = memberId
    // 계정이 바뀌면 이전 회원의 숫자를 즉시 지운다.
    setState({ count: 0, capped: false })
    if (memberId == null) return undefined

    let disposed = false
    const load = createThrottledLoader(async () => {
      try {
        const result = await messageApi.unreadCount()
        if (disposed || activeMember.current !== memberId) return
        setState({ count: Number(result?.unread_count) || 0, capped: Boolean(result?.capped) })
      } catch {
        // Badge는 보조 정보다. 실패해도 화면 사용을 막지 않고 이전 값을 유지한다.
      }
    }, FOCUS_MIN_INTERVAL_MS)

    load({ force: true })

    const onVisible = () => {
      if (document.visibilityState === 'visible') load()
    }
    const timer = window.setInterval(() => {
      if (document.visibilityState === 'visible') load({ force: true })
    }, POLL_INTERVAL_MS)

    window.addEventListener('focus', onVisible)
    document.addEventListener('visibilitychange', onVisible)
    const offCount = onUnreadCount((count, capped) => {
      if (!disposed) setState({ count: Number(count) || 0, capped })
    })
    const offRefresh = onUnreadRefresh(() => load({ force: true }))

    return () => {
      disposed = true
      window.clearInterval(timer)
      window.removeEventListener('focus', onVisible)
      document.removeEventListener('visibilitychange', onVisible)
      offCount()
      offRefresh()
    }
  }, [memberId])

  return state
}
