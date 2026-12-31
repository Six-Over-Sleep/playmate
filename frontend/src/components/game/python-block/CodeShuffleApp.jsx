import { useCallback, useEffect, useMemo } from 'react'
import { useLocation, useNavigate } from 'react-router-dom'

import PlayScreen from './PlayScreen'
import RankingsScreen from './RankingsScreen'
import RecordsScreen from './RecordsScreen'
import ResultScreen from './ResultScreen'
import StartScreen from './StartScreen'
import TutorialScreen from './TutorialScreen'
import { codeShuffleApi } from './codeShuffleApi'
import { useRequest } from './hooks'
import { ErrorBox, Loading } from './ui'
import { parseView, viewUrl } from './views'
import styles from './codeShuffle.module.css'

export default function CodeShuffleApp({ onSession }) {
  const location = useLocation()
  const navigate = useNavigate()
  const view = useMemo(() => parseView(location.search), [location.search])
  const go = useCallback((name, params, options) => navigate(viewUrl(name, params), options), [navigate])
  const shared = { go, onSession, notice: location.state?.notice }

  return (
    <div className={styles.game}>
      {view.view === 'start' && <StartScreen {...shared} />}
      {view.view === 'tutorial' && <TutorialEntry key={location.key} {...shared} />}
      {view.view === 'play' && <PlayScreen {...shared} runId={view.runId} />}
      {view.view === 'result' && <ResultScreen key={view.runId} {...shared} runId={view.runId} />}
      {view.view === 'records' && <RecordsScreen {...shared} filters={view} />}
      {view.view === 'rankings' && <RankingsScreen {...shared} difficulty={view.difficulty} />}
    </div>
  )
}

function TutorialEntry({ go, onSession }) {
  const { data, error, loading, reload } = useRequest(codeShuffleApi.current, 'tutorial', onSession)
  useEffect(() => {
    const check = () => { if (!document.hidden) reload() }
    const restore = (event) => { if (event.persisted) check() }
    window.addEventListener('focus', check)
    window.addEventListener('pageshow', restore)
    document.addEventListener('visibilitychange', check)
    return () => {
      window.removeEventListener('focus', check)
      window.removeEventListener('pageshow', restore)
      document.removeEventListener('visibilitychange', check)
    }
  }, [reload])

  const exit = () => go('start', {}, { replace: true })
  const running = data?.run
  const ready = !loading && !error && running === null
  return (
    <>
      {!ready && (
        <section className="pq-card">
          {loading ? <Loading>진행 중인 경기 확인 중…</Loading> : running ? (
            <div className={styles.notice}>
              <p>진행 중인 경기가 있어요. 제한 시간은 계속 흐릅니다.</p>
              <button type="button" className="pq-primary" onClick={() => go('play', { runId: running.run_id }, { replace: true })}>이어하기</button>
            </div>
          ) : <ErrorBox message="진행 중인 경기를 확인하지 못했어요." onRetry={reload} />}
          <button type="button" onClick={exit}>게임 메인</button>
        </section>
      )}
      <TutorialScreen active={ready} onExit={exit} />
    </>
  )
}
