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
