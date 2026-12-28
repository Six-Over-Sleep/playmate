import { getDifficulty, MAX_SUBMISSIONS } from '../utils/battleRules'

import styles from '../battleResult.module.css'

const RESULTS = Object.freeze({
  cancelled: {
    emoji: '🚫',
    label: '취소',
    title: '대결 취소',
    description: '경기가 취소되었습니다.',
  },
  win: {
    emoji: '🏆',
    label: '승리',
    title: '승리',
    description:
      '상대방보다 빠르게 문제를 해결했어요!',
  },
  loss: {
    emoji: '💔',
    label: '패배',
    title: '패배',
    description:
      '아쉽지만 다음 대결에서 다시 도전해 보세요.',
  },
  draw: {
    emoji: '🤝',
    label: '무승부',
    title: '무승부',
    description:
      '다음 대결에서 다시 승부를 겨뤄보세요.',
  },
})

const JUDGE_LABELS = {
  ACCEPTED: '정답',
  WRONG_ANSWER: '오답',
  SYNTAX_ERROR: '문법 오류',
  RUNTIME_ERROR: '실행 오류',
  TIME_LIMIT: '시간 초과',
  MEMORY_LIMIT: '메모리 초과',
  OUTPUT_LIMIT: '출력 초과',
  SYSTEM_ERROR: '시스템 오류',
  CANCELLED: '채점 취소',
}

const REASONS = Object.freeze({
  cancelled: '경기 취소',
  void: '무효 경기',
  disconnect: '연결 종료',
  accepted: '정답 제출',
  opponent_accepted: '상대방 정답 제출',
  timeout: '제한 시간 종료',
  forfeit: '중도 포기',
  exhausted: '제출 기회 소진',
})

function formatTime(seconds = 0) {
  if (seconds === null) return '—'
  const value = Math.max(0, Math.floor(seconds))

  return [
    String(Math.floor(value / 60)).padStart(2, '0'),
    String(value % 60).padStart(2, '0'),
  ].join(':')
}

// 전적 카드
function StatCard({ label, value, color }) {
  return (
    <div className={styles.statCard}>
      <small>{label}</small>

      <strong className={color ? styles[color] : ''}>
        {value}
      </strong>
    </div>
  )
}

// 코드 비교 카드
function CodeCard({
  title,
  code,
  own = false,
}) {
  return (
    <article className={styles.codePanel}>
      <header
        className={
          own
            ? styles.ownCodeHeader
            : styles.opponentCodeHeader
        }
      >
        <strong>{title}</strong>
        <small>Python</small>
      </header>

      <pre>
        <code>
          {code?.trim()
            ? code
            : own
              ? '# 작성한 코드가 없습니다.'
              : '# 상대방의 제출 코드가 없습니다.'}
        </code>
      </pre>
    </article>
  )
}

export default function BattleResult({
  difficulty,
  result,
  stats,
  live = false,
  busy = false,
  onRematch,
  onHome,
}) {
  const selected = getDifficulty(difficulty)
  const outcome = RESULTS[result?.outcome]

  const wins = stats?.wins ?? 0
  const losses = stats?.losses ?? 0
  const draws = stats?.draws ?? 0

  const total = wins + losses + draws

  const winRate = total > 0
    ? (wins / total * 100).toFixed(1)
    : '0.0'

  if (!outcome) {
    return (
      <section className={styles.panel}>
        <p>대결 결과를 불러올 수 없습니다.</p>

        <button type="button" onClick={onHome}>
          메인 화면으로
        </button>
      </section>
    )
  }

  return (
    <section
      className={styles.root}
      aria-label="대결 결과"
    >
      {/* 1. 승패 결과 */}
      <header
        className={`${styles.hero} ${styles[result.outcome === 'cancelled' ? 'draw' : result.outcome]}`}
      >
        <div
          className={styles.heroIcon}
          aria-hidden="true"
        >
          {outcome.emoji}
        </div>

        <h1 className={styles.resultTitle}>
          {outcome.title}
        </h1>

        <p className={styles.resultDescription}>
          {live && result.reason === 'forfeit'
            ? result.outcome === 'win'
              ? '상대방이 대결을 포기했습니다.'
              : '대결을 포기했습니다.'
            : live && result.reason === 'disconnect'
              ? result.outcome === 'win'
                ? '상대방의 재접속 유예시간이 초과되었습니다.'
                : '재접속 유예시간 초과로 패배했습니다.'
              : live && result.reason === 'void'
                ? '양쪽 참가자의 연결 종료로 무효 처리되었습니다.'
                : outcome.description}
        </p>

        <span className={styles.difficultyBadge}>
          {selected?.emoji}{' '}
          난이도 {selected?.label} · Python · 1 VS 1
        </span>
      </header>

      {/* 2. 누적 개인 전적 */}
      {!live && (
        <section className={styles.panel}>
          <h2>나의 코딩 배틀 전적</h2>

          <div className={styles.recordGrid}>
            <StatCard
              label="승리 횟수"
              value={`${wins}회`}
              color="winText"
            />

            <StatCard
              label="패배 횟수"
              value={`${losses}회`}
              color="lossText"
            />

            <StatCard
              label="승률"
              value={`${winRate}%`}
            />
          </div>

          <div className={styles.recordSummary}>
            <span>전체 {total}경기</span>
            <span>무승부 {draws}회</span>
          </div>

          <div
            className={styles.recordBar}
            role="img"
            aria-label={`승리 ${wins}회, 패배 ${losses}회, 무승부 ${draws}회`}
          >
            <div
              className={styles.winBar}
              style={{
                width: `${total ? wins / total * 100 : 0}%`,
              }}
            />

            <div
              className={styles.lossBar}
              style={{
                width: `${total ? losses / total * 100 : 0}%`,
              }}
            />

            <div
              className={styles.drawBar}
              style={{
                width: `${total ? draws / total * 100 : 0}%`,
              }}
            />
          </div>

          <div className={styles.legend}>
            <span>
              <i className={styles.winBar} />
              승리
            </span>

            <span>
              <i className={styles.lossBar} />
              패배
            </span>

            <span>
              <i className={styles.drawBar} />
              무승부
            </span>
          </div>

          <small className={styles.notice}>
            현재 화면에서 진행한 임시 대결의 기록입니다.
          </small>
        </section>
      )}

      {/* 3. 이번 대결 결과 */}
      <section className={styles.panel}>
        <h2>이번 대결 결과</h2>

        <div className={styles.statsGrid}>
          <StatCard
            label="경기 결과"
            value={outcome.label}
            color={
              result.outcome === 'win'
                ? 'winText'
                : result.outcome === 'loss'
                  ? 'lossText'
                  : undefined
            }
          />

          <StatCard
            label="경기 소요 시간"
            value={formatTime(result.elapsedSeconds)}
          />

          <StatCard
            label="사용한 제출 기회"
            value={`${result.usedAttempts ?? 0} / ${MAX_SUBMISSIONS}회`}
          />

          <StatCard
            label="난이도"
            value={selected?.name ?? '—'}
          />

          {live && result.outcome !== 'cancelled' && (
            <>
              <StatCard
                label="정답 제출까지 걸린 시간"
                value={formatTime(result.solveElapsedSeconds)}
              />
              <StatCard
                label="테스트 통과"
                value={
                  result.passedCount !== null &&
                  result.totalCount !== null
                    ? `${result.passedCount} / ${result.totalCount}`
                    : '—'
                }
              />
            </>
          )}
        </div>

        {live && result.outcome !== 'cancelled' && (
          <StatCard
            label="이번 경기 획득 XP"
            value={
              result.xpAwarded == null
                ? '?'
                : `+${result.xpAwarded} XP`
            }
            color={
              result.xpAwarded > 0
                ? 'winText'
                : undefined
            }
          />
        )}

        <div className={styles.reason}>
          <span>종료 사유</span>

          <strong>
            {REASONS[result.reason] ?? '대결 종료'}
          </strong>
        </div>
      </section>

      {/* 4. 양쪽 코드 비교 */}
      {result.outcome !== 'cancelled' && (
        <section className={styles.panel}>
          <h2>대결 코드 비교</h2>

          <p className={styles.description}>
            서로의 코드와 문제 해결 방식을 비교해 보세요.
          </p>

          <div className={styles.codeGrid}>
            <CodeCard
              title={live ? '내 마지막 제출 코드' : '내가 작성한 코드'}
              code={result.code}
              own
            />

            <CodeCard
              title="상대방이 제출한 코드"
              code={result.opponentCode}
            />
          </div>

          <small className={styles.notice}>
            상대방 코드는 대결 종료 후 마지막 제출 코드만
            확인할 수 있습니다.
          </small>
        </section>
      )}


      {live && result.outcome !== 'cancelled' && (
        <section className={styles.panel}>
          <h2>이번 대결 제출 이력</h2>

          {result.submissions.length === 0 && (
            <p className={styles.notice}>
              제출한 코드가 없습니다.
            </p>
          )}

          {result.submissions.map(item => (
            <details key={item.id} className={styles.codePanel}>
              <summary>
                {item.attemptNo}차 제출 · {JUDGE_LABELS[item.status] || item.status}
                {item.totalCount !== null &&
                 item.passedCount !== null
                  ? ` · ${item.passedCount}/${item.totalCount} 통과`
                  : ''}
                {!item.charged && ' · 미차감'}
              </summary>

              <pre><code>{item.code || '제출 코드 없음'}</code></pre>
            </details>
          ))}
        </section>
      )}

      {result.outcome !== 'cancelled' && (
        <section className={styles.panel}>
          <h2>문제 해설 및 모범 답안</h2>

          {live ? (
            <>
              {result.problemTitle && (
                <h3>{result.problemTitle}</h3>
              )}

              <CodeCard
                title="모범 답안"
                code={result.solutionCode}
                own
              />

              <p style={{
                whiteSpace: 'pre-wrap',
                overflowWrap: 'anywhere',
                marginTop: 16,
              }}>
                {result.explanation || '등록된 해설이 없습니다.'}
              </p>
            </>
          ) : (
            <div className={styles.review}>
              <span aria-hidden="true">📖</span>
              <strong>대결 후 문제를 복습해 보세요.</strong>
              <p>실제 경기 종료 후 해설을 제공합니다.</p>
            </div>
          )}
        </section>
      )}

      {/* 6. 다시 대결 */}
      <div className={styles.actions}>
        <button
          type="button"
          className={styles.secondaryButton}
          disabled={busy}
          onClick={onHome}
        >
          메인 화면으로
        </button>

        <button
          type="button"
          className={styles.primaryButton}
          disabled={busy}
          onClick={onRematch}
        >
          ⚔️ 다시 대결하기
        </button>
      </div>
    </section>
  )
}
