import { useCallback, useMemo } from 'react'
import { useLocation, useNavigate } from 'react-router-dom'

import PlayScreen from './PlayScreen'
import RankingsScreen from './RankingsScreen'
import RecordsScreen from './RecordsScreen'
import ResultScreen from './ResultScreen'
import StartScreen from './StartScreen'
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
      {view.view === 'play' && <PlayScreen {...shared} runId={view.runId} />}
      {view.view === 'result' && <ResultScreen key={view.runId} {...shared} runId={view.runId} />}
      {view.view === 'records' && <RecordsScreen {...shared} filters={view} />}
      {view.view === 'rankings' && <RankingsScreen {...shared} difficulty={view.difficulty} />}
    </div>
  )
}
