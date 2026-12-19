import test from 'node:test'
import assert from 'node:assert/strict'

import {
  isBattleAuthExpired,
  isBattleRateLimited,
  POLL_BACKOFF_MS,
} from './liveBattleSession.js'

test('HTTP 401 stops authenticated battle session', () => {
  assert.equal(
    isBattleAuthExpired({ status: 401 }),
    true,
  )
})

test('HTTP 403 does not automatically mean session expiration', () => {
  assert.equal(
    isBattleAuthExpired({ status: 403 }),
    false,
  )
})

test('network and server failures preserve session', () => {
  for (const value of [null, {}, { status: 503 }]) {
    assert.equal(isBattleAuthExpired(value), false)
  }
})

test('battle rate limit is recognized', () => {
  assert.equal(isBattleRateLimited({
    status: 429,
    data: { detail: 'BATTLE_RATE_LIMITED' },
  }), true)
})

test('submission cooldown is not confused with API rate limit', () => {
  assert.equal(isBattleRateLimited({
    status: 429,
    data: { detail: 'SUBMISSION_TOO_FREQUENT' },
  }), false)
})

test('polling backoff is bounded', () => {
  assert.equal(POLL_BACKOFF_MS, 60000)
})
