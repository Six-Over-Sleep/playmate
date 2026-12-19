import test from 'node:test'
import assert from 'node:assert/strict'

import {
  reconnectDelay,
  shouldReconnect,
} from './liveBattleReconnect.js'

test('reconnect uses exponential backoff', () => {
  assert.deepEqual(
    [0, 1, 2, 3, 4].map(n => reconnectDelay(n, 0)),
    [1000, 2000, 4000, 8000, 15000],
  )
})

test('reconnect jitter spreads requests', () => {
  assert.equal(reconnectDelay(0, 0.5), 1125)
  assert.equal(reconnectDelay(0, 1), 1250)
})

test('maximum reconnect delay is bounded', () => {
  assert.equal(reconnectDelay(100, 1), 15000)
})

test('superseded socket must not reconnect', () => {
  assert.equal(shouldReconnect(4001), false)
})

test('policy violation must not reconnect', () => {
  assert.equal(shouldReconnect(1008), false)
})

test('temporary errors permit reconnect', () => {
  for (const code of [1001, 1006, 1011, 1013]) {
    assert.equal(shouldReconnect(code), true)
  }
})

test('invalid reconnect attempts are rejected', () => {
  for (const value of [-1, NaN, Infinity, 1.5]) {
    assert.throws(() => reconnectDelay(value))
  }
})

test('invalid jitter is rejected', () => {
  assert.throws(() => reconnectDelay(0, -1))
  assert.throws(() => reconnectDelay(0, 2))
})


test('expired session must not reconnect', () => {
  assert.equal(shouldReconnect(4003), false)
})
