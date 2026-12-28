import test from 'node:test'
import assert from 'node:assert/strict'

import { resolveBattleMode } from './battleConfig.js'

const cases = [
  ['development live', true, '1', 'live'],
  ['development demo', true, '0', 'demo'],
  ['development default', true, undefined, 'demo'],
  ['production live blocked', false, '1', 'disabled'],
  ['production disabled', false, '0', 'disabled'],
  ['unknown environment blocked', undefined, '1', 'disabled'],
  ['invalid flag', true, 'true', 'demo'],
  ['non boolean dev blocked', 'true', '1', 'disabled'],
]

for (const [name, dev, live, expected] of cases) {
  test(name, () => {
    assert.equal(
      resolveBattleMode({ dev, live }),
      expected,
    )
  })
}


test('production beta with isolated HTTPS runner', () => {
  assert.equal(resolveBattleMode({
    dev: false,
    live: '1',
    runnerOrigin: 'https://runner.example.net',
    appOrigin: 'https://playmate.example.com',
  }), 'live')
})

test('production same-origin runner blocked', () => {
  assert.equal(resolveBattleMode({
    dev: false,
    live: '1',
    runnerOrigin: 'https://playmate.example.com',
    appOrigin: 'https://playmate.example.com',
  }), 'disabled')
})

test('production HTTP runner blocked', () => {
  assert.equal(resolveBattleMode({
    dev: false,
    live: '1',
    runnerOrigin: 'http://runner.example.net',
    appOrigin: 'https://playmate.example.com',
  }), 'disabled')
})
