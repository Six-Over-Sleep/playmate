
import test from 'node:test'
import assert from 'node:assert/strict'

import {
  STUDY_CATEGORIES,
  getStudyCategory,
  getStudyCategoryUrl,
  STUDY_TABS,
  GAME_TABS,
  getGrowthView,
  getGrowthUrl,
} from './growthNavigation.js'

test('성장 페이지 기본 진입은 학습실이다', () => {
  assert.deepEqual(getGrowthView('/growth'), {
    section: 'study',
    tab: 'study',
  })
})

test('기존 학습 URL을 유지한다', () => {
  for (const [tab] of STUDY_TABS) {
    const url = new URL(
      getGrowthUrl('study', tab),
      'https://example.test',
    )

    assert.deepEqual(
      getGrowthView(url.pathname, url.search),
      { section: 'study', tab },
    )
  }
})

test('게임 하위 페이지에 직접 접근할 수 있다', () => {
  for (const [tab] of GAME_TABS) {
    const url = getGrowthUrl('game', tab)

    assert.deepEqual(getGrowthView(url), {
      section: 'game',
      tab,
    })
  }
})

test('잘못된 학습 탭은 기본 학습실로 처리한다', () => {
  assert.deepEqual(
    getGrowthView('/growth', '?tab=unknown'),
    { section: 'study', tab: 'study' },
  )
})

test('잘못된 게임 탭은 게임 목록으로 처리한다', () => {
  assert.deepEqual(
    getGrowthView('/growth/game/unknown'),
    { section: 'game', tab: 'list' },
  )
})

test('게임 페이지는 학습 쿼리 파라미터를 무시한다', () => {
  assert.deepEqual(
    getGrowthView('/growth/game', '?tab=wrong'),
    { section: 'game', tab: 'list' },
  )
})
test('6개 게임의 개별 URL 연결 검증', () => {
  const games = [
    'typing',
    'maze',
    'linux',
    'it-quiz',
    'python-block',
    'coding-battle',
  ]

  for (const gameId of games) {
    const url = getGrowthUrl('game', gameId)

    assert.equal(url, `/growth/game/${gameId}`)

    assert.deepEqual(getGrowthView(url), {
      section: 'game',
      tab: 'list',
      gameId,
    })
  }
})

test('study category shortcut URLs', () => {
  assert.equal(STUDY_CATEGORIES.length, 6)

  assert.equal(
    new Set(STUDY_CATEGORIES.map(item => item.id)).size,
    6
  )

  for (const category of STUDY_CATEGORIES) {
    const url = new URL(
      getStudyCategoryUrl(category.id),
      'https://example.test'
    )

    assert.equal(url.pathname, '/growth')
    assert.equal(getStudyCategory(url.search), category.id)
  }
})

test('invalid study category returns safe defaults', () => {
  assert.equal(getStudyCategory('?category=invalid'), null)
  assert.equal(getStudyCategory(''), null)
  assert.equal(getStudyCategoryUrl('invalid'), '/growth')
  assert.equal(getStudyCategoryUrl('../admin'), '/growth')
})
