// 공통 게임 페이지(/growth/game/python-block) 안의 화면을 쿼리로만 구분한다.
// growthNavigation은 경로만 보므로 공통 라우팅을 바꾸지 않아도 뒤로 가기·새로고침이 그대로 동작한다.
export const GAME_PATH = '/growth/game/python-block'

export const DIFFICULTIES = ['EASY', 'NORMAL', 'HARD']
export const DIFFICULTY_FILTERS = ['ALL', ...DIFFICULTIES]
export const MODE_FILTERS = ['ALL', 'RANKED', 'PRACTICE']
export const PAGE_SIZE = 20

const RUN_ID = /^[1-9]\d{0,15}$/
const PAGE = /^[1-9]\d{0,5}$/
const pick = (value, allowed) => (allowed.includes(value) ? value : 'ALL')

/** 주소의 쿼리를 화면 정보로 바꾼다. 알 수 없는 값은 시작 화면이나 기본 필터로 처리한다. */
export function parseView(search = '') {
  const query = new URLSearchParams(search)
  const view = query.get('view')
  if (view === 'tutorial') return { view }

  const run = query.get('run') ?? ''
  const runId = RUN_ID.test(run) ? Number(run) : null

  if (view === 'play') return { view, runId } // run이 없는 기존 주소는 현재 경기로 찾는다
  if (view === 'result' && runId) return { view, runId }
  if (view === 'records') {
    const page = query.get('page') ?? ''
    return {
      view,
      difficulty: pick(query.get('difficulty'), DIFFICULTY_FILTERS),
      mode: pick(query.get('mode'), MODE_FILTERS),
      page: PAGE.test(page) ? Number(page) : 1,
    }
  }
  if (view === 'rankings') {
    return { view, difficulty: pick(query.get('difficulty'), DIFFICULTY_FILTERS) }
  }
  return { view: 'start' }
}

/** 화면 정보를 주소로 바꾼다. 기본값은 생략한다. */
export function viewUrl(view = 'start', params = {}) {
  if (view === 'start') return GAME_PATH
  const query = new URLSearchParams({ view })
  if (params.runId) query.set('run', String(params.runId))
  if (params.difficulty && params.difficulty !== 'ALL') query.set('difficulty', params.difficulty)
  if (params.mode && params.mode !== 'ALL') query.set('mode', params.mode)
  if (params.page > 1) query.set('page', String(params.page))
  return `${GAME_PATH}?${query}`
}
