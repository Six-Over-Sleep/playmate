import test from 'node:test'
import assert from 'node:assert/strict'

import {
  resolveRunnerOrigin,
  LOCAL_RUNNER_ORIGIN,
} from './runnerOrigin.js'

const APP = 'https://playmate.example.com'
const RUNNER = 'https://runner.example.net'

function resolve(configured, appOrigin = APP) {
  return resolveRunnerOrigin({
    dev: false,
    configured,
    appOrigin,
  })
}

test('development preserves local runner', () => {
  assert.equal(
    resolveRunnerOrigin({ dev: true }),
    LOCAL_RUNNER_ORIGIN,
  )
})

test('production accepts a separate HTTPS origin', () => {
  assert.equal(resolve(RUNNER), RUNNER)
})

test('missing production configuration stays disabled', () => {
  assert.equal(resolve(undefined), null)
})

test('insecure HTTP origin is rejected', () => {
  assert.equal(resolve('http://runner.example.net'), null)
})

test('same origin is rejected', () => {
  assert.equal(resolve(APP), null)
})

test('same hostname with a different port is rejected', () => {
  assert.equal(
    resolve('https://playmate.example.com:8443'),
    null,
  )
})

test('invalid origin values are rejected', () => {
  for (const value of [
    '*',
    'null',
    'javascript:alert(1)',
    'https://runner.example.net/path',
    'https://runner.example.net/?a=1',
    'https://user:password@runner.example.net',
  ]) {
    assert.equal(resolve(value), null)
  }
})

test('insecure application origin is rejected', () => {
  assert.equal(
    resolve(RUNNER, 'http://playmate.example.com'),
    null,
  )
})
