import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { HashRouter, NavLink, useLocation } from 'react-router-dom'
import './src/styles/board-foundation.css'
import './src/styles/base.css'
import './src/components/quiz/quiz.css'
import GamePage from './src/components/game/GamePage.jsx'
import GamePlayPage from './src/components/game/GamePlayPage.jsx'
import { getGrowthView } from './src/components/quiz/growthNavigation.js'

function Preview() {
  const location = useLocation()
  const { tab, gameId } = getGrowthView(location.pathname, location.search)
  return <main className="pq-page"><div className="pq-card" style={{marginBottom: 20}}>
    <strong>PLAYMATE · 로컬 QA 전용</strong>
    <small>가상 회원 QA-1 / 격리 DB / 실제 게임 API 및 화면 · Discord 로그인 및 나머지 4개 게임 실행은 검증 범위 아님</small>
    <nav className="pq-between" aria-label="QA 메뉴">{[['rankings','랭킹'],['history','나의 게임 기록'],['typing','타자 게임'],['maze','미로찾기']].map(([id,label]) => <NavLink key={id} to={'/growth/game/'+id}>{label}</NavLink>)}</nav>
  </div>{gameId ? (['typing','maze'].includes(gameId) ? <GamePlayPage gameId={gameId}/> : <p>이 게임의 실제 플레이는 별도 QA가 필요합니다.</p>) : <GamePage tab={tab || 'rankings'}/>}</main>
}
createRoot(document.getElementById('root')).render(<StrictMode><HashRouter><Preview/></HashRouter></StrictMode>)
