import { useCallback, useState } from 'react'

import bank from './bank'
import MazeApp from './MazeApp'
import styles from './maze.module.css'

/**
 * 공통 게임 페이지(GamePlayPage)가 import.meta.glob('./*\/index.jsx') 로 지연 로딩하는 미로찾기 진입점(이슈 #292).
 * 주소: /growth/game/maze
 */
export default function MazeGame() {
  const [expired, setExpired] = useState(false)
  const onUnauthorized = useCallback(() => setExpired(true), [])

  if (expired) {
    return (
      <div className={styles.root}>
        <div className={styles.panel} role="alert">
          <h2>{bank.title}</h2>
          <p>로그인이 만료되었습니다. 페이지를 새로고침해 다시 로그인해주세요.</p>
          <button type="button" className={styles.primaryButton} onClick={() => window.location.reload()}>새로고침</button>
        </div>
      </div>
    )
  }
  return <MazeApp onUnauthorized={onUnauthorized} />
}
