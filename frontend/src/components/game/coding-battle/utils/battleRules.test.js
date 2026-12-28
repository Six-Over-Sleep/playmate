import test from 'node:test'
import assert from 'node:assert/strict'

import {
  DIFFICULTIES,
  MAX_PLAYERS,
  MAX_SUBMISSIONS,
  COUNTDOWN_SECONDS,
  getDifficulty,
} from './battleRules.js'

test('최대 참여 인원은 2명이다', () => {
  assert.equal(MAX_PLAYERS, 2)
})

test('최대 제출 기회는 3회이다', () => {
  assert.equal(MAX_SUBMISSIONS, 3)
})

test('카운트다운은 3초이다', () => {
  assert.equal(COUNTDOWN_SECONDS, 3)
})

test('난이도는 하, 중, 상 세 종류이다', () => {
  assert.deepEqual(
    DIFFICULTIES.map(item => item.id),
    ['easy', 'normal', 'hard'],
  )
})

const expectedRules = [
  {
    id: 'easy',
    durationSeconds: 180,
    publicTests: 2,
    hiddenTests: 5,
  },
  {
    id: 'normal',
    durationSeconds: 300,
    publicTests: 3,
    hiddenTests: 7,
  },
  {
    id: 'hard',
    durationSeconds: 600,
    publicTests: 3,
    hiddenTests: 10,
  },
]

for (const expected of expectedRules) {
  test(`${expected.id} 난이도 규칙 검증`, () => {
    const difficulty = getDifficulty(expected.id)

    assert.ok(difficulty)

    assert.equal(
      difficulty.durationSeconds,
      expected.durationSeconds,
    )

    assert.equal(
      difficulty.publicTests,
      expected.publicTests,
    )

    assert.equal(
      difficulty.hiddenTests,
      expected.hiddenTests,
    )
  })
}

test('존재하지 않는 난이도는 null을 반환한다', () => {
  for (const value of [
    'invalid',
    '',
    null,
    undefined,
    123,
    {},
  ]) {
    assert.equal(getDifficulty(value), null)
  }
})

test('난이도 설정은 변경할 수 없다', () => {
  assert.ok(Object.isFrozen(DIFFICULTIES))

  for (const difficulty of DIFFICULTIES) {
    assert.ok(Object.isFrozen(difficulty))
  }
})