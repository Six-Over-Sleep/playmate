import { useEffect, useState } from 'react'

import BattleResult from './BattleResult'
import { battleApi } from '../runtime/liveBattleApi'
import { mapLiveResult } from '../runtime/liveBattleResult'

import styles from '../battleResult.module.css'

export default function LiveBattleResult({
  matchId,
  busy,
  onHome,
  onRematch,
}) {
  const [result, setResult] = useState(null)
  const [error, setError] = useState('')
  const [retry, setRetry] = useState(0)

  useEffect(() => {
    const controller = new AbortController()

    battleApi.result(
      matchId,
      controller.signal,
    ).then(data => {
      if (controller.signal.aborted) return

      setResult(mapLiveResult(data, matchId))
      setError('')
    }).catch(() => {
      if (controller.signal.aborted) return

      setError('경기 결과를 불러오지 못했습니다.')
    })

    return () => controller.abort()
  }, [matchId, retry])

  if (!result) {
    return (
      <section className={styles.root}>
        <div className={styles.panel}>
          <h2>경기 결과</h2>
          <p role={error ? 'alert' : 'status'}>
            {error || '서버 경기 결과를 확인하는 중...'}
          </p>
        </div>

        <div className={styles.actions}>
          <button
            type="button"
            className={styles.secondaryButton}
            disabled={busy}
            onClick={onHome}
          >
            메인 화면으로
          </button>

          {error && (
            <button
              type="button"
              className={styles.primaryButton}
              disabled={busy}
              onClick={() => {
                setError('')
                setRetry(value => value + 1)
              }}
            >
              다시 불러오기
            </button>
          )}
        </div>
      </section>
    )
  }

  return (
    <BattleResult
      difficulty={result.difficulty}
      result={result}
      live
      busy={busy}
      onHome={onHome}
      onRematch={onRematch}
    />
  )
}
