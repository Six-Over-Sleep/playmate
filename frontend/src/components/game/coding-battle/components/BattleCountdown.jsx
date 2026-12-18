import { useEffect, useState } from 'react'

import { getDifficulty } from '../utils/battleRules'

import styles from '../battleArena.module.css'

export default function BattleCountdown({
  difficulty,
  endsAt,
}) {
  const selected = getDifficulty(difficulty)

  const [seconds, setSeconds] = useState(() =>
    Math.max(0, Math.ceil((endsAt - Date.now()) / 1000)),
  )

  useEffect(() => {
    const timer = window.setInterval(() => {
      setSeconds(
        Math.max(0, Math.ceil((endsAt - Date.now()) / 1000)),
      )
    }, 100)

    return () => window.clearInterval(timer)
  }, [endsAt])

  return (
    <section
      className={styles.countdown}
      aria-label="대결 시작 카운트다운"
    >
      <span className={styles.eyebrow}>
        GET READY
      </span>

      <h1>잠시 후 대결이 시작됩니다!</h1>

      <p>두 사람 모두 준비를 완료했어요.</p>

      <div
        key={seconds}
        className={styles.countdownNumber}
        role="timer"
        aria-label={`${seconds}초`}
      >
        {seconds > 0 ? seconds : 'GO!'}
      </div>

      <div className={styles.difficultyBadge}>
        {selected?.emoji}{' '}
        {selected?.name} ·{' '}
        {selected?.durationSeconds / 60}분 · Python
      </div>

      <p>
        문제를 읽고 상대방보다 빠르게 정답을 제출하세요!
      </p>
    </section>
  )
}