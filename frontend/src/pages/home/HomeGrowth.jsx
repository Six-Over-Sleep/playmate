import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { apiRequest } from '../../services/apiClient'
import {
  overallRankingPath,
  number,
} from '../../components/game/gameOverviewModel'
import {
  STUDY_CATEGORIES,
  getStudyCategoryUrl,
} from '../../components/quiz/growthNavigation'
import './homeGrowth.css'

function WeeklyRanking() {
  const [state, setState] = useState({
    data: null,
    loading: true,
    error: '',
  })

  const [revision, setRevision] = useState(0)

  useEffect(() => {
    const controller = new AbortController()

    setState({
      data: null,
      loading: true,
      error: '',
    })

    apiRequest(overallRankingPath(), {
      signal: controller.signal,
      cache: 'no-store',
    })
      .then(data => {
        if (!controller.signal.aborted) {
          setState({ data, loading: false, error: '' })
        }
      })
      .catch(error => {
        if (!controller.signal.aborted) {
          setState({
            data: null,
            loading: false,
            error: error.status === 401
              ? '로그인 후 랭킹을 확인할 수 있습니다.'
              : '랭킹을 불러올 수 없습니다.',
          })
        }
      })

    return () => controller.abort()
  }, [revision])

  const items = state.data?.items ?? []

  return (
    <section className="home-community-panel hg-panel">
      <div className="home-panel-title hg-heading">
        <h2>
          <span aria-hidden="true">🏆</span>
          게임 종합 랭킹
        </h2>
        <Link to="/growth/game/rankings">더보기 ›</Link>
      </div>

      <div className="hg-subheading">
        <span>이번 주 TOP 5</span>
        <small>게임 XP 기준</small>
      </div>

      {state.loading && (
        <p className="hg-message" role="status">
          랭킹을 불러오는 중입니다.
        </p>
      )}

      {state.error && (
        <div className="hg-message" role="alert">
          <p>{state.error}</p>
          <button
            type="button"
            onClick={() => setRevision(value => value + 1)}
          >
            다시 조회
          </button>
        </div>
      )}

      {!state.loading && !state.error && (
        items.length > 0 ? (
          <ol className="hg-rank-list">
            {items.slice(0, 5).map((item, index) => (
              <li
                key={index}
                className={item.is_me ? 'hg-my-row' : ''}
              >
                <span className={`hg-rank hg-rank-${item.rank}`}>
                  {item.rank}
                </span>

                <span className="hg-nickname" title={item.nickname}>
                  {item.nickname}
                  {item.is_me ? ' (나)' : ''}
                </span>

                <strong>{number(item.xp)} XP</strong>
              </li>
            ))}
          </ol>
        ) : (
          <div className="hg-message">
            <span className="hg-empty-icon" aria-hidden="true">🎮</span>
            <strong>아직 이번 주 랭킹이 없어요.</strong>
            <p>첫 번째 게임 기록에 도전해 보세요!</p>
          </div>
        )
      )}

      {state.data?.me && (
        <div className="hg-my-rank">
          <span>나의 순위</span>
          <strong>{number(state.data.me.rank)}위</strong>
          <span>{number(state.data.me.xp)} XP</span>
        </div>
      )}

      <div className="hg-actions">
        <Link to="/growth/game/rankings">전체 랭킹 보기</Link>
        <Link to="/growth/game" className="hg-primary">
          게임하기 ›
        </Link>
      </div>
    </section>
  )
}

function StudyShortcuts() {
  return (
    <section className="home-community-panel hg-panel">
      <div className="home-panel-title hg-heading">
        <h2>
          <span aria-hidden="true">📚</span>
          학습실
        </h2>
        <Link to="/growth">더보기 ›</Link>
      </div>

      <div className="hg-subheading">
        <span>오늘도 한 단계 성장해 보세요.</span>
      </div>

      <div className="hg-study-grid">
        {STUDY_CATEGORIES.map(category => (
          <Link
            key={category.id}
            to={getStudyCategoryUrl(category.id)}
            className={`hg-study-card hg-study-${category.id}`}
          >
            <span aria-hidden="true">{category.icon}</span>
            <strong>{category.title}</strong>
          </Link>
        ))}
      </div>

      <div className="hg-study-note">
        원하는 분야를 선택하고 학습을 시작해 보세요.
      </div>

      <div className="hg-actions">
        <Link to="/growth?tab=stats">나의 학습 통계</Link>
        <Link to="/growth" className="hg-primary">
          학습실 바로가기 ›
        </Link>
      </div>
    </section>
  )
}

export default function HomeGrowth() {
  return (
    <div className="hg-layout">
      <WeeklyRanking />
      <StudyShortcuts />
    </div>
  )
}
