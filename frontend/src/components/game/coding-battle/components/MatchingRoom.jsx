import {
  getDifficulty,
  MAX_PLAYERS,
} from '../utils/battleRules'

import styles from '../battleLobby.module.css'

export default function MatchingRoom({
  difficulty,
  onCancel,
}) {
  const selected = getDifficulty(difficulty)

  return (
    <section
      className={styles.root}
      aria-label="자동 매칭"
    >
      <div className={styles.panel}>
        <header className={styles.header}>
          <div
            className={styles.heroIcon}
            aria-hidden="true"
          >
            🔍
          </div>

          <span className={styles.eyebrow}>
            FINDING OPPONENT
          </span>

          <h1>상대방을 찾고 있어요!</h1>

          <p>
            같은 난이도를 선택한 사용자와
            매칭하고 있어요.
          </p>

          <div className={styles.difficultyBadge}>
            {selected?.emoji}{' '}
            {selected?.name} ·{' '}
            {selected?.durationSeconds / 60}분 · Python
          </div>
        </header>

        <div className={styles.players}>
          <article className={styles.player}>
            <div className={styles.avatar}>👤</div>

            <small>PLAYER 01</small>

            <h2>나</h2>

            <span className={styles.status}>
              매칭 대기 중
            </span>

            <span>❤️ ❤️ ❤️</span>
          </article>

          <strong className={styles.vs}>VS</strong>

          <article
            className={`${styles.player} ${styles.searching}`}
          >
            <div className={styles.searchAvatar}>
              <span aria-hidden="true">?</span>
            </div>

            <small>PLAYER 02</small>

            <h2>매칭 중...</h2>

            <span className={styles.status}>
              상대방 검색 중
            </span>

            <span>❤️ ❤️ ❤️</span>
          </article>
        </div>

        <div className={styles.progressPanel}>
          <div className={styles.between}>
            <span>매칭 인원</span>
            <strong>1 / {MAX_PLAYERS}명</strong>
          </div>

          <progress
            className={styles.progress}
            value={1}
            max={MAX_PLAYERS}
            aria-label="매칭 진행 인원"
          />

          <p role="status">
            동일 난이도의 상대방을 기다리고 있어요.
          </p>
        </div>

        <div className={styles.tip}>
          <span aria-hidden="true">💡</span>

          <div>
            <strong>알고 계셨나요?</strong>

            <p>
              일반 코드 실행은 제출 기회를
              차감하지 않아요. 충분히 테스트한 후
              정답을 제출해 보세요!
            </p>
          </div>
        </div>

        <button
          type="button"
          className={styles.secondaryButton}
          disabled={!onCancel}
          onClick={onCancel}
        >
          매칭 취소
        </button>
      </div>
    </section>
  )
}