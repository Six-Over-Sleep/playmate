export const DIFFICULTY_LABELS = { ALL: '전체', EASY: 'EASY', NORMAL: 'NORMAL', HARD: 'HARD' }
export const DIFFICULTY_HINTS = { EASY: '짧은 코드로 가볍게', NORMAL: '조건과 반복을 차근차근', HARD: '긴 흐름을 한 번에' }
export const MODE_LABELS = { ALL: '전체', RANKED: '공식', PRACTICE: '연습' }

export const STATUS = {
  CLEARED: { label: '성공', title: '정답이에요!', text: '코드 블록을 올바른 순서로 완성했어요.' },
  FAILED: { label: '실패', title: '제출 기회를 모두 썼어요', text: '아래 정답과 해설을 보고 다시 도전해보세요.' },
  EXPIRED: { label: '시간 초과', title: '시간이 끝났어요', text: '제한 시간 안에 완성하지 못했어요. 정답을 확인해보세요.' },
  ABANDONED: { label: '포기', title: '경기를 포기했어요', text: '정답과 해설을 확인하고 다시 도전할 수 있어요.' },
}

export const modeLabel = (isRanked) => (isRanked ? '공식 도전' : '연습')

/** 소요 시간. 값이 없으면 기록이 없다는 뜻이므로 0으로 바꾸지 않는다. */
export function formatDuration(milliseconds) {
  if (milliseconds == null || !Number.isFinite(milliseconds)) return '—'
  const tenths = Math.floor(Math.max(0, milliseconds) / 100)
  const minutes = Math.floor(tenths / 600)
  const seconds = `${Math.floor(tenths / 10) % 60}.${tenths % 10}초`
  return minutes ? `${minutes}분 ${seconds}` : seconds
}

export const runDuration = (run) => (run.finished_at
  ? Date.parse(run.finished_at) - Date.parse(run.started_at)
  : null)

export const formatLimit = (milliseconds) => {
  const seconds = Math.round(milliseconds / 1000)
  if (seconds < 60) return `${seconds}초`
  return seconds % 60 ? `${Math.floor(seconds / 60)}분 ${seconds % 60}초` : `${seconds / 60}분`
}

const orDash = (value, unit) => (value == null ? '—' : `${value.toLocaleString('ko-KR')}${unit}`)
export const formatScore = (score) => orDash(score, '점')
export const formatRate = (rate) => orDash(rate, '%')

export function formatDate(value) {
  return new Date(value).toLocaleString('ko-KR', {
    timeZone: 'Asia/Seoul', month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit',
  })
}

/** 서버가 확정한 XP 상태를 안내 문구로 바꾼다. */
export function xpMessage({ xp_status: status, xp_awarded: awarded, is_ranked: isRanked }) {
  switch (status) {
    case 'AWARDED': return `${awarded} XP를 받았어요.`
    case 'DAILY_LIMIT': return awarded > 0
      ? `오늘 받을 수 있는 XP 한도에 도달해 ${awarded} XP를 받았어요.`
      : '오늘 받을 수 있는 XP 한도에 도달했어요.'
    case 'ALREADY': return '이 문제의 XP는 이미 받았어요.'
    case 'INELIGIBLE': return isRanked ? '이번 경기는 XP 지급 조건을 충족하지 못했어요.' : '연습 경기는 XP를 지급하지 않아요.'
    case 'UNAVAILABLE': return '지금은 XP를 지급할 수 없어요. 경기 기록은 정상 저장됐어요.'
    default: return 'XP 지급 상태를 확인하지 못했어요.'
  }
}
