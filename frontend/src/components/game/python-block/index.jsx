import { useCallback, useState } from 'react'

import CodeShuffleApp from './CodeShuffleApp'

/**
 * 공통 게임 페이지(GamePlayPage)가 지연 로딩하는 Code Shuffle 진입점.
 * 주소: /growth/game/python-block (화면 구분은 views.js의 ?view= 쿼리)
 */
export default function CodeShuffleGame() {
  const [expired, setExpired] = useState(false)
  const onSession = useCallback(() => setExpired(true), [])

  if (expired) {
    return (
      <div className="pq-card" role="alert">
        <h2>로그인이 만료되었어요</h2>
        <p>다시 로그인하면 진행 중인 경기를 이어서 할 수 있어요. 제한 시간은 계속 흐르고 있어요.</p>
        <div>
          <button type="button" className="pq-primary" onClick={() => window.location.reload()}>다시 로그인</button>
        </div>
      </div>
    )
  }
  return <CodeShuffleApp onSession={onSession} />
}
