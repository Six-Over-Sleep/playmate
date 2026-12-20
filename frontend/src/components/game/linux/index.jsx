import { useCallback, useState } from 'react'

import LinuxQuestApp from './LinuxQuestApp'

/**
 * 공통 게임 페이지(GamePlayPage)가 import.meta.glob('./*\/index.jsx') 로 지연 로딩하는 LINUX QUEST 진입점.
 * 주소: /growth/game/linux (플레이 화면은 /growth/game/linux?play=1)
 */
export default function LinuxGame() {
  const [expired, setExpired] = useState(false)
  const onUnauthorized = useCallback(() => setExpired(true), [])

  if (expired) {
    return (
      <div className="lq-shell-error" role="alert">
        <h1>LINUX QUEST</h1>
        <p>로그인이 만료되었습니다. 페이지를 새로고침해 다시 로그인해주세요.</p>
        <button type="button" className="lq-btn" onClick={() => window.location.reload()}>새로고침</button>
      </div>
    )
  }
  return <LinuxQuestApp onUnauthorized={onUnauthorized} />
}
