import test from 'node:test'
import assert from 'node:assert/strict'

import {
  toLocalTime,
  mapLiveProblem,
} from './liveBattleState.js'

test('server countdown uses remaining server time', () => {
  assert.equal(
    toLocalTime(
      '2026-12-19T01:00:03Z',
      '2026-12-19T01:00:00Z',
      1000,
    ),
    4000,
  )
})

test('invalid timestamp is rejected', () => {
  assert.throws(() =>
    toLocalTime('invalid', 'invalid', 1000),
  )
})

test('public problem mapping excludes private fields', () => {
  const mapped = mapLiveProblem({
    title: 'Server problem',
    description: 'Description',
    input_description: 'Input',
    output_description: 'Output',
    constraints: 'Constraints',
    starter_code: 'print(input())',
    public_tests: [
      { input: '1', output: '1', hidden: 'SECRET' },
    ],
    answer_key: 'SECRET',
  })

  assert.deepEqual(mapped.examples, [
    { input: '1', output: '1' },
  ])

  assert.equal(mapped.starterCode, 'print(input())')
  assert.equal(JSON.stringify(mapped).includes('SECRET'), false)
})

test('invalid public problem is rejected', () => {
  assert.throws(() => mapLiveProblem(null))
  assert.throws(() => mapLiveProblem({ title: 'Invalid' }))
})
