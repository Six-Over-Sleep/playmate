// The public API uses UI game IDs, not database slugs.
export const GAMES = [
  { id: 'typing', title: '파이썬 타자 게임', icon: '⌨️', metric: '최고 분당 타수', defaultDifficulty: 'NORMAL' },
  { id: 'maze', title: '미로찾기', icon: '🧩', metric: '최단 탈출 시간', defaultDifficulty: 'NORMAL' },
  { id: 'linux', title: '리눅스 게임', icon: '🐧', metric: '타임어택 클리어 수', defaultDifficulty: 'NORMAL' },
  { id: 'it-quiz', title: 'IT 상식 퀴즈', icon: '💡', metric: '최고 점수', defaultDifficulty: 'NORMAL' },
  { id: 'python-block', title: 'Code Shuffle', icon: '🐍', metric: '누적 공식 점수', defaultDifficulty: 'ALL' },
  { id: 'coding-battle', title: '실시간 코딩 배틀', icon: '⚔️', metric: '누적 승리 · 승률', defaultDifficulty: 'ALL' },
]
export const findGame = id => GAMES.find(game => game.id === id)
export const difficultyLabel = value => ({ ALL: '전체 난이도', EASY: '초급', NORMAL: '중급', HARD: '고급', BEGINNER: '초급', INTERMEDIATE: '중급', ADVANCED: '고급', easy: '초급', medium: '중급', hard: '고급' })[value] ?? '—'
export const number = value => value == null ? '—' : Number(value).toLocaleString('ko-KR', { maximumFractionDigits: 2 })
export const rate = value => value == null ? '—' : `${number(value)}%`
export function duration(ms) {
  if (ms == null) return '—'
  const seconds = Number(ms) / 1000
  if (seconds < 60) return `${number(seconds)}초`
  return `${Math.floor(seconds / 60)}분 ${number(seconds % 60)}초`
}
export function rankValue(game, item) {
  if (!item || item.value == null) return '—'
  if (game === 'typing') return `${number(item.value)}타/분`
  if (game === 'maze') return duration(item.value)
  if (game === 'linux') return `${number(item.value)}개 · ${number(item.score)}점`
  if (game === 'coding-battle') return `${number(item.value)}승`
  return `${number(item.value)}점`
}
export function resultLabels(game) {
  if (game === 'coding-battle' || game === 'it-quiz') return { win: '승리', loss: '패배', rate: '승률' }
  return { win: '성공', loss: '실패', rate: '성공률' }
}
export function outcomeLabel(game, outcome) {
  const labels = resultLabels(game)
  return ({ WIN: labels.win, LOSS: labels.loss, DRAW: '무승부' })[outcome] ?? '—'
}
export function pageInfo(total, offset, limit) {
  return { current: Math.floor(offset / limit) + 1, pages: Math.max(1, Math.ceil(total / limit)), previous: offset > 0, next: offset + limit < total }
}
export function rankingPath(game, { period = 'all', scope = 'all', difficulty, offset = 0 } = {}) {
  const params = new URLSearchParams({ period, scope })
  if (!game) return `/gamezone/rankings/overview?${params}`
  if (!findGame(game)) throw new Error('지원하지 않는 게임입니다.')
  params.set('difficulty', difficulty ?? findGame(game).defaultDifficulty)
  params.set('limit', '20')
  params.set('offset', String(offset))
  return `/gamezone/rankings/${game}?${params}`
}
export const RANKING_PERIODS = [
  ['day', '일간'],
  ['week', '주간'],
  ['month', '월간'],
  ['all', '전체'],
]

export function overallRankingPath({
  period = 'week',
  scope = 'all',
  limit = 5,
  offset = 0,
} = {}) {
  const params = new URLSearchParams({
    period,
    scope,
    limit: String(limit),
    offset: String(offset),
  })

  return `/gamezone/rankings/overall?${params}`
}

export function recordsPath(game, offset = 0) {
  const params = new URLSearchParams({ limit: '20', offset: String(offset) })
  if (game) {
    if (!findGame(game)) throw new Error('지원하지 않는 게임입니다.')
    params.set('game', game)
  }
  return `/gamezone/me/records?${params}`
}
