const STATUS_LABELS = {
  QUEUED: '채점 중',
  RUNNING: '채점 중',
  ACCEPTED: '정답 제출 완료',
  WRONG_ANSWER: '오답',
  SYNTAX_ERROR: '문법 오류',
  RUNTIME_ERROR: '실행 오류',
  TIME_LIMIT: '실행 시간 초과',
  MEMORY_LIMIT: '메모리 제한 초과',
  OUTPUT_LIMIT: '출력 제한 초과',
  SYSTEM_ERROR: '채점 환경 오류',
  CANCELLED: '채점 취소',
}

export function getRemainingAttempts(player) {
  const value = player?.remaining_attempts

  return Number.isInteger(value) &&
    value >= 0 && value <= 3
    ? value
    : 0
}

export function getLivePlayerStatus(player, expired = false) {
  if (!player) return '상태 확인 중'

  if (player.submission_pending === true) {
    return '채점 중'
  }

  if (player.submission_status === 'ACCEPTED') {
    return '정답 제출 완료'
  }

  if (expired) return '경기 종료 대기'

  if (player.used_attempts === 3) {
    return '제출 기회 소진'
  }

  return STATUS_LABELS[player.submission_status] ||
    '코드 작성 중'
}

export function canSubmitLive({
  player,
  ready,
  busy,
  expired,
  retry,
  accepted = false,
}) {
  if (busy) return false

  // 신규 제출이 아닌 기존 요청 복구는
  // 경기 마감 이후에도 허용한다.
  if (retry) return true

  return ready === true &&
    !expired &&
    !accepted &&
    player?.can_submit === true &&
    player?.submission_pending === false &&
    getRemainingAttempts(player) > 0
}

export function getLiveSubmitLabel({
  player,
  busy,
  retry,
  expired,
  accepted,
}) {
  if (busy) return '채점 중...'

  if (retry) return '제출 결과 다시 확인'

  if (
    accepted ||
    player?.submission_status === 'ACCEPTED'
  ) {
    return '정답 제출 완료'
  }

  if (player?.submission_pending) {
    return '채점 결과 대기 중'
  }

  if (expired) return '제출 시간 종료'

  const attempts = getRemainingAttempts(player)

  if (attempts === 0) return '제출 기회 소진'

  if (!player?.can_submit) return '제출 불가'

  return `정답 제출 (${attempts}/3)`
}

const DEFINITE_REJECTIONS = new Set([
  'INVALID_SOURCE_CODE',
  'INVALID_PAYLOAD',
  'IDEMPOTENCY_CONFLICT',
  'MATCH_NOT_RUNNING',
  'MATCH_NOT_STARTED',
  'PLAYER_NOT_READY',
  'DEADLINE_EXCEEDED',
  'SUBMISSION_PENDING',
  'ATTEMPTS_EXHAUSTED',
  'ALREADY_ACCEPTED',
  'SUBMISSION_LIMIT_REACHED',
  'SUBMISSION_TOO_FREQUENT',
])

export function isDefiniteRejection(error, job) {
  return !job?.submissionId &&
    [409, 422, 429].includes(error?.status) &&
    DEFINITE_REJECTIONS.has(error?.data?.detail)
}

export function getSubmissionError(error) {
  const messages = {
    BATTLE_RATE_LIMITED: '요청이 많습니다. 잠시 후 기존 제출을 다시 확인해 주세요.',
    INVALID_SOURCE_CODE: 'Python 코드를 확인해 주세요.',
    INVALID_PAYLOAD: '제출 형식이 올바르지 않습니다.',
    SUBMISSION_TOO_FREQUENT: '잠시 후 다시 제출해 주세요.',
    SUBMISSION_PENDING: '이미 채점 중인 제출이 있습니다.',
    ATTEMPTS_EXHAUSTED: '제출 기회를 모두 사용했습니다.',
    DEADLINE_EXCEEDED: '정답 제출 시간이 종료되었습니다.',
    ALREADY_ACCEPTED: '이미 정답을 제출했습니다.',
    SUBMISSION_LIMIT_REACHED: '최대 재시도 횟수에 도달했습니다.',
    MATCH_NOT_RUNNING: '현재 제출할 수 없는 경기입니다.',
    MATCH_NOT_STARTED: '아직 대결이 시작되지 않았습니다.',
    PLAYER_NOT_READY: '준비 상태를 확인해 주세요.',
    IDEMPOTENCY_CONFLICT: '제출 요청 상태가 일치하지 않습니다.',
  }

  return messages[error?.data?.detail] ||
    '서버에서 제출 결과를 확인하지 못했습니다.'
}
