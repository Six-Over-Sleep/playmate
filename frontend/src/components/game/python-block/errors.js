// 서버 오류를 화면 문구로 바꾼다. 서버 문자열은 그대로 보여주지 않아 내부 정보가 화면에 나오지 않는다.
const CODE_MESSAGES = {
  SCHEMA_MISSING: '게임을 준비하고 있어요. 잠시 후 다시 찾아주세요.',
  GAME_MISSING: '게임을 준비하고 있어요. 잠시 후 다시 찾아주세요.',
  GAME_NOT_PUBLISHED: '아직 공개되지 않은 게임이에요. 공개되면 바로 도전할 수 있어요.',
  BANK_INVALID: '문제를 불러오지 못해 지금은 시작할 수 없어요. 잠시 후 다시 시도해주세요.',
  NO_PROBLEMS: '지금 출제할 수 있는 문제가 없어요.',
  PROBLEM_UNAVAILABLE: '문제를 출제하지 못했어요. 잠시 후 다시 시도해주세요.',
  NO_COHORT: '기수 정보가 확인된 회원만 게임을 시작할 수 있어요.',
  RUN_IN_PROGRESS: '진행 중인 경기가 있어요. 이어서 하거나 먼저 끝내주세요.',
  RUN_EXPIRED: '제한 시간이 지나 경기가 종료되었어요.',
  RUN_FINISHED: '이미 끝난 경기예요.',
  RUN_NOT_FOUND: '경기를 찾을 수 없어요.',
  RUN_DATA_INVALID: '경기 기록을 불러오지 못했어요.',
  REQUEST_ID_REUSED: '제출 상태를 다시 확인했어요. 순서를 확인한 뒤 다시 제출해주세요.',
  RETRY_NOT_FINISHED: '끝난 경기만 다시 도전할 수 있어요.',
  PROBLEM_RETIRED: '더 이상 출제되지 않는 문제라 다시 도전할 수 없어요.',
  PROBLEM_DIFFICULTY_CHANGED: '문제의 난이도가 바뀌어 다시 도전할 수 없어요.',
  DIFFICULTY_MISMATCH: '이전 경기와 난이도가 달라 다시 도전할 수 없어요.',
  INVALID_FORMAT: '제출한 순서를 확인하지 못했어요. 제출 기회는 줄지 않았어요.',
  SUBMISSION_MISMATCH: '제출한 순서를 확인하지 못했어요. 제출 기회는 줄지 않았어요.',
  RATE_LIMITED: '요청이 많아 잠시 쉬어가야 해요. 조금 뒤에 다시 시도해주세요.',
}

/**
 * 반환: null(취소된 요청) 또는 { code, status, message, session, uncertain }.
 * uncertain은 서버가 요청을 처리했는지 알 수 없는 실패다. 실패로 단정하지 않고 상태를 복구해야 한다.
 */
export function describeError(error) {
  if (error?.name === 'AbortError') return null
  const status = error?.status
  const code = typeof error?.data?.code === 'string' ? error.data.code : null
  const info = (message, extra) => ({ code, status, message, session: false, uncertain: false, ...extra })

  if (status === 401) return info('로그인이 만료되었어요. 다시 로그인해주세요.', { session: true })
  if (!status) return info('서버와 연결하지 못했어요. 인터넷 연결을 확인해주세요.', { uncertain: true })
  const uncertain = status >= 500 || status === 408
  if (code && Object.hasOwn(CODE_MESSAGES, code)) return info(CODE_MESSAGES[code], { uncertain })
  if (uncertain) return info('서비스 연결이 원활하지 않아요. 잠시 후 다시 시도해주세요.', { uncertain })
  if (status === 429) return info(CODE_MESSAGES.RATE_LIMITED, { code: 'RATE_LIMITED' })
  if (status === 422) return info('요청 내용을 확인하지 못했어요. 화면을 새로고침한 뒤 다시 시도해주세요.')
  if (status === 403) return info('이 기능을 이용할 권한이 없어요.')
  if (status === 404) return info('요청한 정보를 찾을 수 없어요.')
  return info('요청을 처리하지 못했어요. 잠시 후 다시 시도해주세요.')
}

/** GET /config의 준비 상태 사유를 같은 문구로 바꾼다. */
export function reasonMessage(reason) {
  return CODE_MESSAGES[reason] ?? CODE_MESSAGES.SCHEMA_MISSING
}
