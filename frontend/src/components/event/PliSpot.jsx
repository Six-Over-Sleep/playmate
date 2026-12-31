import { useEffect, useRef, useState } from 'react'
import alien from '../../assets/home-insight-alien.png'
import { apiRequest } from '../../services/apiClient'
import { getApiUrl } from '../../config/api'
import { sharedLiveFeed, createRefreshGate } from '../game/gameOverviewLive'
import './pliSpot.css'

export default function PliSpot({ spot, placement, inactiveMascot = false }) {
  const [status, setStatus] = useState(null)
  const [busy, setBusy] = useState(false)
  const pending = useRef(false)
  const terminal = useRef(false)
  const path = '/events/pli/' + encodeURIComponent(spot)
  const active = status?.enabled === true && !status.claimed

  useEffect(() => {
    const controller = new AbortController()
    const gate = createRefreshGate(async () => {
      try {
        const result = await apiRequest(path, { signal: controller.signal, cache: 'no-store' })
        if (controller.signal.aborted || terminal.current) return
        if (result.claimed) terminal.current = true
        setStatus(result)
      } catch (error) {
        if (!controller.signal.aborted && !terminal.current && [401, 403].includes(error.status)) setStatus(null)
      }
    }, { gap: 1000 })
    const refresh = () => { if (document.visibilityState !== 'hidden' && !terminal.current) gate.refresh() }
    const unsubscribe = active ? sharedLiveFeed({ document, window,
      open: () => new EventSource(getApiUrl('/gamezone/events'), { withCredentials: true }),
    }).subscribe(() => gate.refresh()) : null
    if (!terminal.current) gate.refresh(true)
    document.addEventListener('visibilitychange', refresh)
    window.addEventListener('focus', refresh)
    return () => {
      unsubscribe?.()
      gate.stop()
      controller.abort()
      document.removeEventListener('visibilitychange', refresh)
      window.removeEventListener('focus', refresh)
    }
  }, [path, active])

  async function claim(event) {
    event.stopPropagation()
    if (pending.current || terminal.current) return
    pending.current = true
    setBusy(true)
    let tab = null
    try {
      tab = window.open('', '_blank')
      if (tab) tab.opener = null
    } catch { tab = null }
    const requestClaim = () => apiRequest(path + '/claim', {
      method: 'POST', headers: { 'X-Playmate-Event': '1' }, cache: 'no-store',
    })
    try {
      let result
      try { result = await requestClaim() } catch (error) {
        // Retry an ambiguous network error once; the server is idempotent.
        if (error.status && error.status < 500) throw error
        result = await requestClaim()
      }
      const url = new URL(result.form_url)
      if (url.protocol !== 'https:' || url.hostname !== 'forms.gle') throw new Error('신청 링크가 올바르지 않습니다.')
      terminal.current = true
      setStatus({ enabled: true, claimed: true })
      if (tab && !tab.closed) tab.location.replace(url.href)
      else window.location.assign(url.href)
    } catch (error) {
      try { tab?.close() } catch { /* Browser may have closed the tab. */ }
      const detail = error.data?.detail
      if (detail?.code === 'ALREADY_FOUND') {
        terminal.current = true
        setStatus({ enabled: true, claimed: true })
      }
      if (error.status === 401) setStatus(null)
      window.alert(detail?.message || error.message || '다시 시도해 주세요.')
    } finally {
      pending.current = false
      setBusy(false)
    }
  }

  if (!status || status.claimed) return null
  if (!status.enabled) return inactiveMascot
    ? <img className="home-insight-alien" src={alien} alt="" aria-hidden="true" />
    : null
  return <button type="button" className={'pli-spot pli-spot--' + placement} aria-label="숨은 플리 발견" disabled={busy} onClick={claim}>
    <img src={alien} alt="" draggable={false} />
  </button>
}
