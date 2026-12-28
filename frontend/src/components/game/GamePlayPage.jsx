import { lazy, Suspense } from 'react'
import { useNavigate } from 'react-router-dom'

const modules = import.meta.glob('./*/index.jsx')

const gameComponents = Object.fromEntries(
  Object.entries(modules).map(([path, loader]) => [
    path.split('/')[1],
    lazy(loader),
  ]),
)

export default function GamePlayPage({ gameId }) {
  const navigate = useNavigate()
  const GameComponent = gameComponents[gameId]

  return (
    <section className="pq-panel">
      <div className="pq-between">
        <button
          type="button"
          onClick={() => navigate('/growth/game')}
        >
          ← 게임 목록
        </button>
      </div>

      {GameComponent ? (
        <Suspense fallback={<p>게임을 불러오는 중...</p>}>
          <GameComponent key={gameId} />
        </Suspense>
      ) : (
        <div className="pq-card pq-game-empty">
          <h2>게임 개발 중</h2>
          <p>아직 개발 중인 게임입니다.</p>
        </div>
      )}
    </section>
  )
}