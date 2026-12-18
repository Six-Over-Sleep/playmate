export const STUDY_TABS = [
  ['study', '학습실'],
  ['wrong', '오답노트'],
  ['saved', '저장 문제'],
  ['stats', '학습 통계'],
]

export const GAME_TABS = [
  ['list', '게임 목록'],
  ['rankings', '랭킹'],
  ['history', '게임 기록'],
]

// 개별 게임 식별자
export const GAME_IDS = [
  'typing',
  'maze',
  'linux',
  'it-quiz',
  'python-block',
  'coding-battle',
]

// 현재 URL에 따른 페이지 및 탭 결정
export function getGrowthView(pathname, search = '') {
  const path = pathname.replace(/\/+$/, '')

  if (path === '/growth/game' || path.startsWith('/growth/game/')) {
    const requested = path.slice('/growth/game/'.length)

    // 개별 게임 페이지 처리
    if (GAME_IDS.includes(requested)) {
      return {
        section: 'game',
        tab: 'list',
        gameId: requested,
      }
    }

    const tab = GAME_TABS.some(([id]) => id === requested)
      ? requested
      : 'list'

    return { section: 'game', tab }
  }

  const requested = new URLSearchParams(search).get('tab')

  const tab = STUDY_TABS.some(([id]) => id === requested)
    ? requested
    : 'study'

  return { section: 'study', tab }
}

// 메뉴 및 게임 이동 URL 생성
export function getGrowthUrl(section, tab) {
  if (section === 'game') {
    if (GAME_IDS.includes(tab)) {
      return `/growth/game/${tab}`
    }

    return ['rankings', 'history'].includes(tab)
      ? `/growth/game/${tab}`
      : '/growth/game'
  }

  return STUDY_TABS.some(([id]) => id === tab) && tab !== 'study'
    ? `/growth?tab=${tab}`
    : '/growth'
}