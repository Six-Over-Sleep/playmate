import {
  DIFFICULTIES,
  MAX_SUBMISSIONS,
  COUNTDOWN_SECONDS,
  getDifficulty,
} from '../utils/battleRules'

import styles from '../codingBattle.module.css'

const GAME_STEPS = [
  {
    emoji: '🎚️',
    title: '난이도 선택',
    description:
      '하·중·상 중 원하는 난이도를 선택해 주세요. 난이도에 따라 문제의 수준과 제한 시간이 달라져요.',
  },
  {
    emoji: '🔍',
    title: '상대방 매칭',
    description:
      '같은 난이도를 선택한 상대방과 자동으로 매칭돼요. 모든 대결은 1:1로 진행됩니다.',
  },
  {
    emoji: '⏳',
    title: '대결 준비',
    description:
      `두 사람 모두 준비를 마치면 ${COUNTDOWN_SECONDS}초 카운트다운 후 동일한 문제가 공개돼요.`,
  },
  {
    emoji: '💻',
    title: '코드 작성 및 실행',
    description:
      'Python으로 문제를 해결하고 공개 테스트 케이스를 통해 작성한 코드를 자유롭게 실행해 보세요.',
  },
  {
    emoji: '🎯',
    title: '정답 제출',
    description:
      `제출 기회는 총 ${MAX_SUBMISSIONS}번! 공개·비공개 테스트 케이스를 모두 통과해야 정답으로 인정돼요.`,
  },
  {
    emoji: '🏆',
    title: '승패 결정',
    description:
      '모든 테스트를 통과한 제출 중 서버에 가장 먼저 접수된 제출의 사용자가 승리해요.',
  },
]

const GAME_RULES = [
  {
    emoji: '❤️',
    title: `제출 기회는 단 ${MAX_SUBMISSIONS}번`,
    description:
      '오답, 문법 오류, 런타임 오류, 시간 및 메모리 초과가 발생한 제출은 기회가 차감돼요. 일반 코드 실행은 차감되지 않아요.',
  },
  {
    emoji: '⏱️',
    title: '난이도별 제한 시간',
    description:
      '하 3분 · 중 5분 · 상 10분. 제한 시간이 종료되면 추가 제출은 불가능하지만, 마감 전에 접수된 코드는 끝까지 채점해요.',
  },
  {
    emoji: '⚖️',
    title: '공정한 승패 판정',
    description:
      '채점 완료 시간이 아닌 서버 제출 접수 순서를 기준으로 승리자를 결정해요.',
  },
  {
    emoji: '📝',
    title: '공개 및 비공개 테스트',
    description:
      '공개 테스트는 직접 실행해 볼 수 있어요. 비공개 테스트는 정답 제출 시 서버에서만 검증해요.',
  },
  {
    emoji: '💔',
    title: '제출 기회 소진',
    description:
      '제출 기회를 모두 사용하면 추가 제출이 불가능해요. 상대방은 정답을 맞히거나 제한 시간이 끝날 때까지 계속 대결할 수 있어요.',
  },
  {
    emoji: '🤝',
    title: '무승부 및 중도 포기',
    description:
      '제한 시간이 종료되거나 양쪽 모두 제출 기회를 소진했을 때 정답자가 없다면 무승부예요. 중도 포기 시 패배 처리돼요.',
  },
  {
    emoji: '🔄',
    title: '네트워크 연결 끊김',
    description:
      '일시적으로 연결이 끊겨도 재접속할 수 있어요. 단, 게임 시간은 계속 진행돼요.',
  },
  {
    emoji: '🛡️',
    title: '시스템 오류',
    description:
      '채점 서버 장애나 중복 요청으로는 제출 기회가 차감되지 않아요.',
  },
  {
    emoji: '📖',
    title: '대결 종료 후 복습',
    description:
      '대결 결과와 제출 코드, 모범 답안 및 문제 해설을 확인하고 다시 도전할 수 있어요.',
  },
]

export default function BattleMain({
  difficulty,
  onDifficultyChange,
  onStart,
}) {
  const selected = getDifficulty(difficulty)

  // 유효한 난이도 및 대결 시작 핸들러 확인
  const canStart =
    Boolean(selected) && typeof onStart === 'function'

  return (
    <section
      className={styles.root}
      aria-label="실시간 코딩 스피드 배틀"
    >
      {/* 1. 게임 제목 */}
      <header className={styles.hero}>
        <span
          className={styles.heroIcon}
          aria-hidden="true"
        >
          ⚔️
        </span>

        <span className={styles.eyebrow}>
          PLAYMATE · GAME ZONE
        </span>

        <h1>실시간 코딩 스피드 배틀</h1>

        <p>같은 문제, 같은 시간, 단 세 번의 기회!</p>

        <p>
          상대방보다 빠르고 정확하게 코드를 완성해 보세요.
        </p>
      </header>

      {/* 2. 게임 진행 단계 - 접기 / 펼치기 */}
      <details
        className={`${styles.panel} ${styles.guide}`}
      >
        <summary className={styles.guideSummary}>
          <span
            className={styles.guideIcon}
            aria-hidden="true"
          >
            📖
          </span>

          <span className={styles.guideTitle}>
            <strong>게임 진행 단계</strong>

            <small>
              처음이라면 게임 진행 방법을 확인해 보세요.
            </small>
          </span>

          <span
            className={styles.guideChevron}
            aria-hidden="true"
          />
        </summary>

        <div className={styles.guideContent}>
          <p className={styles.description}>
            아래 순서대로 대결을 진행해 보세요!
          </p>

          <div className={styles.steps}>
            {GAME_STEPS.map((step, index) => (
              <article
                key={step.title}
                className={styles.step}
              >
                <div className={styles.stepHeader}>
                  <span aria-hidden="true">
                    {step.emoji}
                  </span>

                  <small>
                    STEP{' '}
                    {String(index + 1).padStart(2, '0')}
                  </small>
                </div>

                <strong>{step.title}</strong>

                <p>{step.description}</p>
              </article>
            ))}
          </div>

          <div className={styles.ruleGuide}>
            <h3>📌 대결 전 꼭 확인해 주세요!</h3>

            {GAME_RULES.map(rule => (
              <div
                key={rule.title}
                className={styles.ruleItem}
              >
                <span aria-hidden="true">
                  {rule.emoji}
                </span>

                <div>
                  <strong>{rule.title}</strong>
                  <p>{rule.description}</p>
                </div>
              </div>
            ))}
          </div>
        </div>
      </details>

      {/* 3. 난이도 선택 */}
      <div className={styles.panel}>
        <fieldset className={styles.fieldset}>
          <legend>난이도 선택</legend>

          <p className={styles.description}>
            동일한 난이도를 선택한 사용자와 매칭됩니다.
          </p>

          <div className={styles.difficultyGrid}>
            {DIFFICULTIES.map(item => (
              <label
                key={item.id}
                className={[
                  styles.difficultyCard,
                  difficulty === item.id
                    ? styles.selected
                    : '',
                ]
                  .filter(Boolean)
                  .join(' ')}
              >
                <input
                  type="radio"
                  name="coding-battle-difficulty"
                  value={item.id}
                  checked={difficulty === item.id}
                  onChange={() =>
                    onDifficultyChange(item.id)
                  }
                />

                <span
                  className={styles.difficultyIcon}
                  aria-hidden="true"
                >
                  {item.emoji}
                </span>

                <small>{item.name}</small>

                <strong>난이도 {item.label}</strong>

                <span className={styles.duration}>
                  제한 시간 {item.durationSeconds / 60}분
                </span>

                <p>{item.description}</p>
              </label>
            ))}
          </div>
        </fieldset>
      </div>

      {/* 4. 대결 정보 */}
      <div className={styles.panel}>
        <h2>대결 정보</h2>

        <div className={styles.rulesGrid}>
          <div>
            <small>참여 인원</small>
            <strong>1 VS 1</strong>
          </div>

          <div>
            <small>제출 기회</small>

            <strong
              aria-label={`${MAX_SUBMISSIONS}회`}
            >
              {'❤️ '.repeat(MAX_SUBMISSIONS).trim()}
            </strong>
          </div>

          <div>
            <small>제한 시간</small>

            <strong>
              {selected
                ? `${selected.durationSeconds / 60}분`
                : '—'}
            </strong>
          </div>

          <div>
            <small>프로그래밍 언어</small>
            <strong>Python</strong>
          </div>
        </div>

        <div className={styles.testInfo}>
          <div>
            <span>공개 테스트 케이스</span>

            <strong>
              {selected?.publicTests ?? '—'}개
            </strong>
          </div>

          <div>
            <span>비공개 테스트 케이스</span>

            <strong>
              {selected?.hiddenTests ?? '—'}개
            </strong>
          </div>

          <div className={styles.testTotal}>
            <span>전체 테스트 케이스</span>

            <strong>
              {selected
                ? selected.publicTests +
                  selected.hiddenTests
                : '—'}
              개
            </strong>
          </div>
        </div>

        <p className={styles.description}>
          코드 실행은 자유롭게 할 수 있으며, 정답 제출은
          최대 {MAX_SUBMISSIONS}회 가능합니다.
        </p>

        {/* 5. 대결 시작 버튼 */}
        <button
          type="button"
          className={styles.startButton}
          disabled={!canStart}
          onClick={onStart}
          aria-describedby="battle-matching-status"
        >
          ⚔️ 1:1 대결 시작
        </button>

        <small
          id="battle-matching-status"
          className={styles.notice}
        >
          {canStart
            ? '동일한 난이도의 상대방과 대결을 시작해 보세요!'
            : '실시간 매칭 기능 준비 중입니다.'}
        </small>
      </div>
    </section>
  )
}