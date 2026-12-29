import test from 'node:test'
import assert from 'node:assert/strict'
import { createSoloRound, resolveMazeProblems, typingReward } from './soloRound.js'

function fixture(overrides = {}) {
  let sequence = 0
  const calls = []
  const api = {
    start: async body => { calls.push(['start', body]); return { status: 'RUNNING', match_id: '99' } },
    finish: async (id, body) => { calls.push(['finish', id, body]); return { status: 'FINISHED', match_id: id, outcome: 'SUCCESS' } },
    cancel: async id => { calls.push(['cancel', id]) },
    ...overrides,
  }
  return { round: createSoloRound(api, () => `uuid-${++sequence}`), calls }
}
const tick = () => new Promise(resolve => setImmediate(resolve))

test('parallel start and finish calls are shared, completed result is reused', async () => {
  const { round, calls } = fixture()
  const a = round.start({ difficulty: 'EASY' })
  assert.equal(a, round.start({ difficulty: 'EASY' }))
  await a
  const b = round.finish('99', { code: 'hello', pasted: false })
  assert.equal(b, round.finish('99', { code: 'hello', pasted: false }))
  await b
  await round.finish('99', { code: 'hello', pasted: false })
  assert.deepEqual(calls.map(c => c[0]), ['start', 'finish'])
  assert.equal(calls[0][1].request_id, 'uuid-1')
  assert.equal(calls[1][2].request_id, 'uuid-2')
})

test('start retry preserves UUID after network failure', async () => {
  const requests = []
  const { round } = fixture({ start: async body => {
    requests.push(body.request_id)
    if (requests.length === 1) throw new Error('offline')
    return { status: 'RUNNING', match_id: '99' }
  } })
  await assert.rejects(round.start({ difficulty: 'EASY' }))
  await round.start({ difficulty: 'EASY' })
  assert.deepEqual(requests, ['uuid-1', 'uuid-1'])
})

test('finish retry preserves immutable payload and UUID', async () => {
  const requests = []
  const { round } = fixture({ finish: async (id, body) => {
    requests.push(body)
    if (requests.length === 1) throw new Error('offline')
    return { status: 'FINISHED', match_id: id, outcome: 'FAILURE' }
  } })
  await round.start({ difficulty: 'EASY' })
  await assert.rejects(round.finish('99', { code: 'wrong', pasted: false }))
  await assert.rejects(round.finish('99', { code: 'changed', pasted: false }), /다릅니다/)
  const result = await round.finish('99', { code: 'wrong', pasted: false })
  assert.equal(result.outcome, 'FAILURE')
  assert.deepEqual(requests[0], requests[1])
})

test('reset cancels unfinished session, not a submitted one', async () => {
  const { round, calls } = fixture()
  await round.start({ difficulty: 'EASY' })
  round.reset()
  await tick()
  assert.deepEqual(calls.at(-1), ['cancel', '99'])
  await round.start({ difficulty: 'EASY' })
  await round.finish('99', { code: 'hello' })
  round.reset()
  await tick()
  assert.equal(calls.filter(c => c[0] === 'cancel').length, 1)
})

test('late start after reset is cancelled', async () => {
  let release
  const { round, calls } = fixture({ start: () => new Promise(resolve => { release = resolve }) })
  const pending = round.start({ difficulty: 'EASY' })
  await tick()
  round.reset()
  release({ status: 'RUNNING', match_id: '99' })
  await assert.rejects(pending, /변경된/)
  await tick()
  assert.deepEqual(calls, [['cancel', '99']])
})

test('expired start needs a new request, expired finish is not a saved result', async () => {
  const ids = []
  const { round } = fixture({ start: async body => {
    ids.push(body.request_id)
    return { status: ids.length === 1 ? 'EXPIRED' : 'RUNNING', match_id: '99' }
  }, finish: async () => ({ status: 'EXPIRED', match_id: '99' }) })
  await assert.rejects(round.start({ difficulty: 'EASY' }))
  await round.start({ difficulty: 'EASY' })
  assert.notEqual(ids[0], ids[1])
  await assert.rejects(round.finish('99', { code: 'x' }), /만료/)
})

test('maze uses assigned server order and rejects mismatched banks', () => {
  const level = { segments: [['right', 2], ['up', 3]], problems: [{ id: 'a', steps: 3 }, { id: 'b', steps: 2 }] }
  const challenge = { version: 1, hearts: 3, problem_ids: ['b', 'a'] }
  assert.deepEqual(resolveMazeProblems(level, challenge, 1, 3).map(p => p.id), ['b', 'a'])
  assert.throws(() => resolveMazeProblems(level, { ...challenge, problem_ids: ['a', 'b'] }, 1, 3))
  assert.throws(() => resolveMazeProblems(level, { ...challenge, problem_ids: ['b', 'b'] }, 1, 3))
  assert.throws(() => resolveMazeProblems(level, challenge, 2, 3))
})

test('typing records failures and practice separately from XP', () => {
  assert.deepEqual(typingReward({ outcome: 'FAILURE', xp_awarded: 0, details: { practice: false, reward_status: 'INELIGIBLE' } }), {
    status: 'INCOMPLETE', earned_xp: 0, duration_ms: undefined, recorded: true, outcome: 'FAILURE', practice: false,
  })
  assert.equal(typingReward({ outcome: 'SUCCESS', xp_awarded: 0, details: { practice: true, reward_status: 'PASTED' } }).status, 'PASTED')
  assert.equal(typingReward({ outcome: 'SUCCESS', xp_awarded: 0, details: { reward_status: 'ALREADY' } }).recorded, true)
})
