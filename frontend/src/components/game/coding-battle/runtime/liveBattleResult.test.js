import test from 'node:test'
import assert from 'node:assert/strict'

import {
  isTerminalLobby,
  selectMatchId,
  mapLiveResult,
} from './liveBattleResult.js'

const terminal = {
  state: 'finished',
  match_id: '500',
}

const data = {
  match_id: '500',
  outcome: 'win',
  finish_reason: 'ACCEPTED',
  difficulty: 'easy',
  elapsed_seconds: 84,
  solve_elapsed_seconds: 78,
  used_attempts: 2,
  passed_count: 7,
  total_count: 7,
  code: 'print(1)',
  opponent_code: 'print(2)',
  solution_code: 'print(1)',
  explanation: 'Explanation',
  submissions: [],
}

test('terminal lobby recognized', () => {
  assert.equal(isTerminalLobby(terminal), true)
  assert.equal(isTerminalLobby({ state: 'cancelled' }), true)
  assert.equal(isTerminalLobby({ state: 'playing' }), false)
})

test('idle queue preserves previous result', () => {
  assert.equal(
    selectMatchId({ state: 'idle' }, terminal),
    '500',
  )
})

test('new match overrides previous result', () => {
  assert.equal(
    selectMatchId({
      state: 'matched',
      match_id: '501',
    }, terminal),
    '501',
  )
})

test('rematch waiting does not reopen previous result', () => {
  assert.equal(
    selectMatchId({ state: 'waiting' }, terminal),
    null,
  )
})

test('home with no previous match remains idle', () => {
  assert.equal(
    selectMatchId({ state: 'idle' }, null),
    null,
  )
})

test('active match can detect final state after queue clears', () => {
  assert.equal(
    selectMatchId({ state: 'idle' }, {
      state: 'playing',
      match_id: '500',
    }),
    '500',
  )
})

test('maps authoritative result values', () => {
  const result = mapLiveResult(data, '500')

  assert.equal(result.outcome, 'win')
  assert.equal(result.solveElapsedSeconds, 78)
  assert.equal(result.usedAttempts, 2)
  assert.equal(result.passedCount, 7)
})

test('opponent acceptance is mapped to loss reason', () => {
  const result = mapLiveResult({
    ...data,
    outcome: 'loss',
  }, '500')

  assert.equal(result.reason, 'opponent_accepted')
})

test('forfeit is preserved', () => {
  assert.equal(
    mapLiveResult({
      ...data,
      finish_reason: 'FORFEIT',
    }, '500').reason,
    'forfeit',
  )
})

test('timeout draw is preserved', () => {
  const result = mapLiveResult({
    ...data,
    outcome: 'draw',
    finish_reason: 'TIMEOUT',
    passed_count: null,
    total_count: null,
  }, '500')

  assert.equal(result.outcome, 'draw')
  assert.equal(result.passedCount, null)
})

test('cancelled result does not show code or solution', () => {
  const result = mapLiveResult({
    ...data,
    outcome: 'cancelled',
    finish_reason: 'CANCELLED',
  }, '500')

  assert.equal(result.code, null)
  assert.equal(result.solutionCode, null)
  assert.equal(result.opponentCode, null)
  assert.deepEqual(result.submissions, [])
})

test('wrong match result is rejected', () => {
  assert.throws(() => mapLiveResult(data, '501'))
})

test('private result fields are not propagated', () => {
  const result = mapLiveResult({
    ...data,
    hidden_tests: 'SECRET',
    answer_key: 'SECRET',
  }, '500')

  assert.equal(
    JSON.stringify(result).includes('SECRET'),
    false,
  )
})

test('missing solve time remains null', () => {
  assert.equal(
    mapLiveResult({
      ...data,
      solve_elapsed_seconds: null,
    }, '500').solveElapsedSeconds,
    null,
  )
})

test('maps authoritative XP award', () => {
  const result = mapLiveResult({
    ...data,
    xp_awarded: 30,
  }, '500')

  assert.equal(result.xpAwarded, 30)
})

test('preserves partial XP award', () => {
  assert.equal(
    mapLiveResult({
      ...data,
      xp_awarded: 10,
    }, '500').xpAwarded,
    10,
  )
})

test('preserves zero XP award', () => {
  assert.equal(
    mapLiveResult({
      ...data,
      xp_awarded: 0,
    }, '500').xpAwarded,
    0,
  )
})

test('missing XP remains unknown', () => {
  assert.equal(
    mapLiveResult(data, '500').xpAwarded,
    null,
  )
})

test('invalid XP values are rejected', () => {
  for (const value of [-10, 1.5, '30', null]) {
    assert.equal(
      mapLiveResult({
        ...data,
        xp_awarded: value,
      }, '500').xpAwarded,
      null,
    )
  }
})

test('loss never displays awarded XP', () => {
  assert.equal(
    mapLiveResult({
      ...data,
      outcome: 'loss',
      xp_awarded: 30,
    }, '500').xpAwarded,
    0,
  )
})

test('forfeit never displays awarded XP', () => {
  assert.equal(
    mapLiveResult({
      ...data,
      finish_reason: 'FORFEIT',
      xp_awarded: 30,
    }, '500').xpAwarded,
    0,
  )
})
