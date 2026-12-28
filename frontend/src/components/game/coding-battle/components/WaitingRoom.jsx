import {
  getDifficulty,
  MAX_SUBMISSIONS,
  COUNTDOWN_SECONDS,
} from '../utils/battleRules'

import styles from '../battleLobby.module.css'

const RUNTIME_CHECKS = [
  ['editor', '코드 에디터 로딩'],
  ['python', 'Python 실행 환경 로딩'],
  ['runner', '테스트 실행 환경 준비'],
]

function PlayerCard({
  number,
  nickname,
  avatarUrl,
  ready,
}) {
  return (
    <article
      className={[
        styles.player,
        ready ? styles.playerReady : '',
      ].filter(Boolean).join(' ')}
    >
      <div className={styles.avatar}>
        {avatarUrl ? (
          <img src={avatarUrl} alt="" />
        ) : (
          <span aria-hidden="true">👤</span>
        )}
      </div>

      <small>PLAYER {number}</small>

      <h2>{nickname}</h2>

      <span
        className={ready ? styles.ready : styles.status}
      >
        {ready ? '✓ 준비 완료' : '준비 중'}
      </span>

      <span
        aria-label={`제출 기회 ${MAX_SUBMISSIONS}회`}
      >
        {'❤️ '.repeat(MAX_SUBMISSIONS).trim()}
      </span>
    </article>
  )
}

export default function WaitingRoom({
  difficulty,
  player,
  opponent,
  runtime = {},
  readyLocked = false,
  busy = false,
  onReady,
  onCancel,
}) {
  const selected = getDifficulty(difficulty)

  const runtimeReady = RUNTIME_CHECKS.every(
    ([key]) => runtime[key] === 'ready',
  )

  const bothReady = Boolean(
    player?.ready && opponent?.ready,
  )

  return (
    <section
      className={styles.root}
      aria-label="대결 대기실"
    >
      <div className={styles.panel}>
        <header className={styles.header}>
          <div
            className={styles.heroIcon}
            aria-hidden="true"
          >
            ⚔️
          </div>

          <span className={styles.eyebrow}>
            BATTLE WAITING ROOM
          </span>

          <h1>상대방을 찾았어요!</h1>

          <p>
            두 사람 모두 준비를 마치면
            대결이 시작됩니다.
          </p>

          <div className={styles.difficultyBadge}>
            {selected?.emoji}{' '}
            {selected?.name} ·{' '}
            {selected?.durationSeconds / 60}분 · Python
          </div>
        </header>

        <div className={styles.players}>
          <PlayerCard
            number="01"
            nickname={player?.nickname ?? '나'}
            avatarUrl={player?.avatarUrl}
            ready={player?.ready}
          />

          <strong className={styles.vs}>VS</strong>

          <PlayerCard
            number="02"
            nickname={opponent?.nickname ?? '상대방'}
            avatarUrl={opponent?.avatarUrl}
            ready={opponent?.ready}
          />
        </div>

        <div className={styles.runtimePanel}>
          <h2>대결 환경 준비</h2>

          <p>
            원활한 대결을 위해 실행 환경을 준비합니다.
          </p>

          {RUNTIME_CHECKS.map(([key, label]) => {
            const state = runtime[key] ?? 'loading'

            return (
              <div
                key={key}
                className={styles.runtimeRow}
              >
                <span>{label}</span>

                <strong
                  className={
                    state === 'ready'
                      ? styles.readyText
                      : state === 'error'
                        ? styles.errorText
                        : styles.loadingText
                  }
                >
                  {state === 'ready'
                    ? '✓ 완료'
                    : state === 'error'
                      ? '실패'
                      : '로딩 중...'}
                </strong>
              </div>
            )
          })}
        </div>

        <div className={styles.matchInfo}>
          <div>
            <small>참여 인원</small>
            <strong>2 / 2명</strong>
          </div>

          <div>
            <small>제한 시간</small>
            <strong>
              {selected?.durationSeconds / 60}분
            </strong>
          </div>

          <div>
            <small>제출 기회</small>
            <strong>{MAX_SUBMISSIONS}회</strong>
          </div>
        </div>

        <div className={styles.tip}>
          <span aria-hidden="true">⏳</span>

          <div>
            <strong>대결 시작 안내</strong>

            <p>
              두 사람 모두 준비하면
              {COUNTDOWN_SECONDS}초 카운트다운 후
              동일한 문제가 공개됩니다.
            </p>
          </div>
        </div>

        <button
          type="button"
          className={styles.primaryButton}
          disabled={
            busy || !runtimeReady || bothReady ||
            (readyLocked && player?.ready)
          }
          onClick={() => onReady(!player?.ready)}
        >
          {bothReady
            ? '대결 시작 대기 중...'
            : player?.ready
              ? (readyLocked ? '준비 완료' : '준비 취소')
              : runtimeReady
                ? '준비 완료'
                : '실행 환경 준비 중...'}
        </button>

        <p
          className={styles.notice}
          role="status"
        >
          {bothReady
            ? '서버의 게임 시작 신호를 기다립니다.'
            : player?.ready
              ? '상대방이 준비하기를 기다리고 있어요.'
              : '실행 환경 준비가 완료되면 준비 버튼을 눌러주세요.'}
        </p>

        <button
          type="button"
          className={styles.secondaryButton}
          disabled={busy}
          onClick={onCancel}
        >
          대기실 나가기
        </button>
      </div>
    </section>
  )
}