const TERMINAL_STATES = new Set([
  'finished',
  'cancelled',
])

const ACTIVE_STATES = new Set([
  'waiting',
  'countdown',
  'playing',
  'finishing',
])

export function isTerminalLobby(lobby) {
  return TERMINAL_STATES.has(lobby?.state)
}

export function selectMatchId(queue, previous) {
  if (queue.match_id) {
    return queue.match_id
  }

  if (['waiting', 'reserved'].includes(queue.state)) {
    return null
  }

  // 매칭 종료 후에도 현재 결과 화면을 유지한다.
  if (
    isTerminalLobby(previous) ||
    ACTIVE_STATES.has(previous?.state)
  ) {
    return previous.match_id
  }

  return null
}

function safeCount(value) {
  return Number.isInteger(value) && value >= 0
    ? value
    : null
}

export function mapLiveResult(data, matchId) {
  if (
    !data ||
    data.match_id !== matchId ||
    !['win', 'loss', 'draw', 'cancelled']
      .includes(data.outcome) ||
    !['easy', 'normal', 'hard']
      .includes(data.difficulty)
  ) {
    throw new Error('잘못된 경기 결과입니다.')
  }

  const reason = {
    ACCEPTED: data.outcome === 'loss'
      ? 'opponent_accepted'
      : 'accepted',
    TIMEOUT: 'timeout',
    BOTH_EXHAUSTED: 'exhausted',
    FORFEIT: 'forfeit',
    DISCONNECT: 'disconnect',
    CANCELLED: 'cancelled',
    VOID: 'void',
  }[data.finish_reason]

  if (!reason) {
    throw new Error('잘못된 경기 종료 사유입니다.')
  }

  const text = value =>
    typeof value === 'string' ? value : null

  const cancelled = data.outcome === 'cancelled'

  return {
    outcome: data.outcome,
    difficulty: data.difficulty,
    reason,
    xpAwarded:
      data.outcome === 'win' &&
      data.finish_reason === 'ACCEPTED'
        ? safeCount(data.xp_awarded)
        : 0,
    elapsedSeconds: safeCount(data.elapsed_seconds),
    solveElapsedSeconds: safeCount(
      data.solve_elapsed_seconds,
    ),
    usedAttempts: safeCount(data.used_attempts),
    passedCount: safeCount(data.passed_count),
    totalCount: safeCount(data.total_count),
    problemTitle: cancelled
      ? null
      : text(data.problem?.title),
    code: cancelled ? null : text(data.code),
    opponentCode: cancelled
      ? null
      : text(data.opponent_code),
    solutionCode: cancelled
      ? null
      : text(data.solution_code),
    explanation: cancelled
      ? null
      : text(data.explanation),
    submissions: cancelled
      ? []
      : (Array.isArray(data.submissions)
          ? data.submissions
          : []).map(item => ({
            id: text(item.submission_id),
            attemptNo: safeCount(item.attempt_no),
            status: text(item.judge_status),
            code: text(item.code),
            passedCount: safeCount(item.passed_count),
            totalCount: safeCount(item.total_count),
            charged: item.charge_attempt === true,
          })),
  }
}
