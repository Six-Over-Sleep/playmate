import { useEffect, useRef, useState } from 'react'

import {
  getDifficulty,
  MAX_SUBMISSIONS,
} from '../utils/battleRules'
import PythonEditor from './PythonEditor'
import {
  DRAFT_SAVE_DELAY_MS,
  loadDraft,
  saveDraft,
  connectionLabel,
} from '../runtime/liveBattleDraft'
import styles from '../battleArena.module.css'
import PythonRunConsole from './PythonRunConsole'

import {
  getRemainingAttempts,
  getLivePlayerStatus,
} from '../runtime/liveSubmissionUi'

// UI 확인용 예시 문제
// 실제 게임에서는 서버로부터 전달받도록 변경
const SAMPLE_PROBLEM = Object.freeze({
  title: '두 정수의 합',
  description:
    '두 정수 A와 B가 주어졌을 때 두 수의 합을 출력하세요.',
  input:
    '첫 번째 줄에 두 정수 A와 B가 공백으로 구분되어 주어집니다.',
  output:
    '첫 번째 줄에 A와 B의 합을 출력합니다.',
  constraints:
    '-1,000 ≤ A, B ≤ 1,000',
  examples: [
    {
      input: '3 5',
      output: '8',
    },
    {
      input: '-2 7',
      output: '5',
    },
  ],
  starterCode: '# 코드를 작성하세요.\n\n',
})

function formatTime(seconds) {
  const minutes = Math.floor(seconds / 60)
  const remaining = seconds % 60

  return [
    String(minutes).padStart(2, '0'),
    String(remaining).padStart(2, '0'),
  ].join(':')
}

function PlayerStatus({
  number,
  nickname,
  attempts = MAX_SUBMISSIONS,
  status,
  connectionState,
}) {
  return (
    <div className={styles.player}>
      <small>PLAYER {number}</small>

      <strong>{nickname}</strong>

      <span
        className={styles.hearts}
        aria-label={`남은 제출 기회 ${attempts}회`}
      >
        {Array.from(
          { length: MAX_SUBMISSIONS },
          (_, index) => (
            <span key={index} aria-hidden="true">
              {index < attempts ? '❤️' : '🩶'}
            </span>
          ),
        )}
      </span>

      <span className={styles.playerStatus}>
        {status}
      </span>

      {connectionState && (
        <small role="status">
          {connectionLabel(connectionState)}
        </small>
      )}
    </div>
  )
}

export default function BattleArena({
  difficulty,
  endsAt,
  onFinish,
  serverProblem = null,
  playerName = '나',
  opponentName = '테스트 상대방',
  forceExpired = false,
  liveMatchId = null,
  liveMemberId = null,
  playerProgress = null,
  opponentProgress = null,
  onSubmissionState,
  onForfeit,
  forfeitBusy = false,
}) {
  const selected = getDifficulty(difficulty)
  const leaveDialogRef = useRef(null)
  const live = serverProblem !== null
  const problem = serverProblem || SAMPLE_PROBLEM

  const draftEnabled = live && !!liveMemberId && !!liveMatchId

  const [draft] = useState(() =>
    draftEnabled
      ? loadDraft(liveMemberId, liveMatchId)
      : { code: null, available: true },
  )

  const [code, setCode] = useState(
    draft.code ?? problem.starterCode,
  )

  const [saveFailed, setSaveFailed] = useState(!draft.available)
  const latestCode = useRef(code)

  function updateCode(nextCode) {
    latestCode.current = nextCode
    setCode(nextCode)
  }

  // 마지막 수정 후 500ms에 저장한다.
  useEffect(() => {
    if (!draftEnabled) return

    const timer = window.setTimeout(() => {
      setSaveFailed(!saveDraft(
        liveMemberId, liveMatchId, code,
      ))
    }, DRAFT_SAVE_DELAY_MS)

    return () => window.clearTimeout(timer)
  }, [code, draftEnabled, liveMemberId, liveMatchId])

  // 새로고침 직전 및 화면 이탈 시 마지막 코드를 보존한다.
  useEffect(() => {
    if (!draftEnabled) return

    const flush = () => {
      saveDraft(
        liveMemberId,
        liveMatchId,
        latestCode.current,
      )
    }

    window.addEventListener('pagehide', flush)

    return () => {
      window.removeEventListener('pagehide', flush)
      flush()
    }
  }, [draftEnabled, liveMemberId, liveMatchId])

  const [seconds, setSeconds] = useState(() =>
    Math.max(
      0,
      Math.ceil((endsAt - Date.now()) / 1000),
    ),
  )

  const [localAttempts, setAttempts] = useState(MAX_SUBMISSIONS)

  const attempts = live
    ? getRemainingAttempts(playerProgress)
    : localAttempts

  const opponentAttempts = live
    ? getRemainingAttempts(opponentProgress)
    : MAX_SUBMISSIONS

  const examples = live
    ? problem.examples
    : difficulty === 'easy'
    ? problem.examples
    : [
        ...problem.examples,
        { input: '12 15', output: '27' },
      ]

  const expired = forceExpired || seconds === 0

  const progress = selected
    ? Math.max(
        0,
        Math.min(
          100,
          (seconds / selected.durationSeconds) * 100,
        ),
      )
    : 0

  // 실제 시각을 기준으로 남은 시간 계산
  useEffect(() => {
    const timer = window.setInterval(() => {
      setSeconds(
        Math.max(
          0,
          Math.ceil((endsAt - Date.now()) / 1000),
        ),
      )
    }, 250)

    return () => window.clearInterval(timer)
  }, [endsAt])

  // 제한 시간 종료 시 결과 화면으로 이동
  useEffect(() => {
    if (live || !expired) return

    onFinish({
      reason: 'timeout',
      code,
      usedAttempts: MAX_SUBMISSIONS - attempts,
    })
  }, [live, expired, code, attempts, onFinish])

  // 코드 초기화
  function handleResetCode() {
    if (Date.now() >= endsAt) return

    if (
      window.confirm(
        '작성한 코드를 초기화하시겠어요?',
      )
    ) {
      if (Date.now() < endsAt) {
        updateCode(problem.starterCode)
      }
    }
  }

  // 대결 포기 확인 모달 열기
  function handleLeave() {
    if (live && (
      expired || forfeitBusy || Date.now() >= endsAt
    )) return

    if (Date.now() >= endsAt) {
      onFinish({
        reason: 'timeout',
        code,
        usedAttempts: MAX_SUBMISSIONS - attempts,
      })
      return
    }

    const dialog = leaveDialogRef.current

    if (dialog && !dialog.open) {
      dialog.showModal()
    }
  }

  // 모달 닫기
  function closeLeaveDialog() {
    leaveDialogRef.current?.close()
  }

  // 대결 종료 및 결과 화면 이동
  function confirmLeave() {
    closeLeaveDialog()

    if (live) {
      if (!expired && !forfeitBusy &&
          Date.now() < endsAt) {
        onForfeit?.()
      }
      return
    }

    onFinish({
      reason: Date.now() >= endsAt ? 'timeout' : 'forfeit',
      code,
      usedAttempts: MAX_SUBMISSIONS - attempts,
    })
  }

  return (
    <section
      className={styles.root}
      aria-label="코딩 대결"
    >
      {/* 1. 실시간 대결 상태 */}
      <header className={styles.battleHeader}>
        <div className={styles.scoreboard}>
          <PlayerStatus
            number="01"
            nickname={playerName}
            attempts={attempts}
            connectionState={
              live ? playerProgress?.connection_state : null
            }
            status={
              live
                ? getLivePlayerStatus(playerProgress, expired)
                : expired ? '대결 종료' : '코드 작성 중'
            }
          />

          <div className={styles.timerArea}>
            <small>남은 시간</small>

            <strong
              className={[
                styles.timer,
                seconds <= 30
                  ? styles.timerWarning
                  : '',
              ].filter(Boolean).join(' ')}
              role="timer"
            >
              {formatTime(seconds)}
            </strong>

            <span className={styles.difficultyBadge}>
              {selected?.emoji}{' '}
              난이도 {selected?.label}
            </span>
          </div>

          <PlayerStatus
            number="02"
            nickname={opponentName}
            attempts={opponentAttempts}
            connectionState={
              live ? opponentProgress?.connection_state : null
            }
            status={
              live
                ? getLivePlayerStatus(opponentProgress, expired)
                : expired ? '대결 종료' : '대기 중'
            }
          />
        </div>

        <progress
          className={styles.timeProgress}
          value={progress}
          max={100}
          aria-label="남은 대결 시간"
        />
      </header>

      {/* 2. 대결 화면 */}
      <div className={styles.arenaGrid}>
        {/* 문제 영역 */}
        <article className={styles.problemPanel}>
          <header className={styles.problemHeader}>
            <span className={styles.eyebrow}>
              PROBLEM 01
            </span>

            <h2>{problem.title}</h2>

            <span className={styles.sampleBadge}>
              {live ? '실시간 대결 문제' : '화면 확인용 예시 문제'}
            </span>
          </header>

          <section className={styles.problemSection}>
            <h3>문제 설명</h3>
            <p>{problem.description}</p>
          </section>

          <section className={styles.problemSection}>
            <h3>입력</h3>
            <p>{problem.input}</p>
          </section>

          <section className={styles.problemSection}>
            <h3>출력</h3>
            <p>{problem.output}</p>
          </section>

          <section className={styles.problemSection}>
            <h3>제한 조건</h3>
            <p>{problem.constraints}</p>
          </section>

          <section className={styles.problemSection}>
            <h3>입출력 예시</h3>

            <div className={styles.exampleList}>
              {examples.map(
                (example, index) => (
                  <div
                    key={index}
                    className={styles.example}
                  >
                    <strong>예시 {index + 1}</strong>

                    <div className={styles.exampleGrid}>
                      <div>
                        <small>입력</small>
                        <pre>{example.input}</pre>
                      </div>

                      <div>
                        <small>출력</small>
                        <pre>{example.output}</pre>
                      </div>
                    </div>
                  </div>
                ),
              )}
            </div>
          </section>
        </article>

        {/* 코드 작성 영역 */}
        <div className={styles.workspace}>
          <section className={styles.editorPanel}>
            <header className={styles.editorHeader}>
              <div>
                <h2>코드 에디터</h2>
                <small>Python</small>
              </div>

              <button
                type="button"
                className={styles.resetButton}
                onClick={handleResetCode}
                disabled={expired}
              >
                코드 초기화
              </button>
            </header>

            <PythonEditor
              value={code}
              onChange={nextCode => {
                if (Date.now() < endsAt) {
                  updateCode(nextCode)
                }
              }}
              readOnly={expired}
            />

            <footer className={styles.editorFooter}>
              <span>Python</span>
              <span>
                {draftEnabled && (
                  saveFailed
                    ? '임시 저장 실패 · '
                    : '자동 저장 사용 중 · '
                )}
                {code.length.toLocaleString()}자
              </span>
            </footer>
          </section>

          {/* 공개 테스트 및 실행 결과 */}
          <PythonRunConsole
            code={code}
            examples={examples}
            difficulty={difficulty}
            expired={expired}
            endsAt={endsAt}
            attempts={attempts}
            allowDemoSubmit={!live}
            liveMatchId={liveMatchId}
            liveMemberId={liveMemberId}
            playerProgress={playerProgress}
            onSubmissionState={onSubmissionState}
            onAccepted={({ code, usedAttempts }) => {
              onFinish({
                reason: 'accepted',
                code,
                usedAttempts,
              })
            }}
            onAttemptUsed={() => {
              if (live) return

              setAttempts(previous =>
                Math.max(0, previous - 1),
              )
            }}
          />
        </div>
      </div>

      {/* 3. 대결 종료 */}
      <footer className={styles.battleFooter}>
        <p role="status">
          {expired
            ? '제한 시간이 종료되었습니다.'
            : `남은 제출 기회: ${attempts}회`}
        </p>

        <button
          type="button"
          className={styles.leaveButton}
          disabled={live && (
            expired || forfeitBusy || !onForfeit
          )}
          onClick={handleLeave}
        >
          {live
            ? forfeitBusy
              ? '요청 처리 중...'
              : expired
                ? '최종 결과 대기 중'
                : '대결 포기'
            : expired
              ? '결과 화면 보기'
              : '대결 포기'}
        </button>
      </footer>

      {/* 4. 대결 포기 확인 모달 */}
      <dialog
        ref={leaveDialogRef}
        className={styles.leaveDialog}
        aria-labelledby="leave-dialog-title"
        aria-describedby="leave-dialog-description"
      >
        <div className={styles.dialogContent}>
          <div
            className={styles.dialogIcon}
            aria-hidden="true"
          >
            🚪
          </div>

          <h2 id="leave-dialog-title">
            {expired
              ? '대결이 종료되었습니다.'
              : '대결을 포기하시겠어요?'}
          </h2>

          <p id="leave-dialog-description">
            지금까지 작성한 코드는 결과 화면에서
            확인할 수 있습니다.
          </p>

          {!expired && (
            <div className={styles.dialogWarning}>
              실제 대결에서는 중도 포기 시
              패배 처리됩니다.
            </div>
          )}

          <div className={styles.dialogActions}>
            <button
              type="button"
              className={styles.dialogCancel}
              onClick={closeLeaveDialog}
              autoFocus
            >
              {expired
                ? '닫기'
                : '계속 대결하기'}
            </button>

            <button
              type="button"
              className={styles.dialogConfirm}
              onClick={confirmLeave}
            >
              {expired
                ? '결과 화면으로'
                : '대결 포기'}
            </button>
          </div>
        </div>
      </dialog>
    </section>
  )
}
