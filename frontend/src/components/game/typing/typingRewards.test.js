import assert from 'node:assert/strict'
import test from 'node:test'
import { completionPayload, createRewardController, rewardMessage } from './typingRewards.js'
import { shuffleTypingProblems, typingLevels } from './problems.js'

const problem = typingLevels[0].problems[0]
const deferred = () => { let resolve, reject; const promise = new Promise((yes, no) => { resolve = yes; reject = no }); return { promise, resolve, reject } }

test('all 30 examples retain their reward identity while shuffling', () => {
  const problems = typingLevels.flatMap(level => level.problems)
  assert.equal(new Set(problems.map(p => p.id)).size, 30)
  for (const level of typingLevels) {
    const shuffled = shuffleTypingProblems(level.problems, level.problems[0])
    assert.deepEqual(shuffled.map(p => p.id).sort(), level.problems.map(p => p.id).sort())
    assert.notEqual(shuffled[0], level.problems[0])
  }
})

test('only exact, non-pasted completion generates an API payload', () => {
  assert.equal(completionPayload(problem, 'EASY', problem.code.slice(0, -1), false).status, 'INCOMPLETE')
  assert.equal(completionPayload(problem, 'EASY', problem.code + ' ', false).status, 'INCOMPLETE')
  assert.equal(completionPayload(problem, 'EASY', problem.code, true).status, 'PASTED')
  assert.deepEqual(completionPayload(problem, 'EASY', problem.code, false), {
    problem_id: problem.id, version: 1, difficulty: 'EASY', code: problem.code, pasted: false,
  })
})

test('simultaneous completion effects share a single request and balance update', async () => {
  const request = deferred(), results = []
  let calls = 0, balances = 0
  const controller = createRewardController({ submit: () => { calls++; return request.promise },
    onResult: r => results.push(r), onBalance: () => { balances++ } })
  const first = controller.send({})
  assert.equal(controller.send({}), first)
  request.resolve({ status: 'AWARDED', earned_xp: 5 })
  await first
  await controller.send({})
  assert.equal(calls, 1)
  assert.equal(balances, 1)
  assert.equal(results.at(-1).earned_xp, 5)
})

test('late old round reply cannot replace the new round, but refreshes balance', async () => {
  const old = deferred(), next = deferred(), results = []
  let calls = 0, balances = 0
  const controller = createRewardController({ submit: () => (++calls === 1 ? old.promise : next.promise),
    onResult: r => results.push(r), onBalance: () => { balances++ } })
  const first = controller.send({})
  await Promise.resolve()
  controller.reset()
  const second = controller.send({})
  old.resolve({ status: 'AWARDED', earned_xp: 10 })
  await first
  assert.equal(results.at(-1).status, 'PENDING')
  assert.equal(controller.send({}), second)
  next.resolve({ status: 'ALREADY', earned_xp: 0 })
  await second
  assert.equal(results.at(-1).status, 'ALREADY')
  assert.equal(balances, 2)
})

test('unknown commit result can retry and reconcile ALREADY without inventing a reward', async () => {
  const results = []; let calls = 0
  const controller = createRewardController({ submit: async () => {
    if (++calls === 1) throw new Error('connection lost')
    return { status: 'ALREADY', earned_xp: 0 }
  }, onResult: r => results.push(r), onBalance: async () => { throw new Error('refresh failed') } })
  await controller.send({})
  assert.equal(results.at(-1).status, 'ERROR')
  await controller.send({}, true)
  assert.equal(results.at(-1).status, 'ALREADY')
  assert.match(rewardMessage(results.at(-1)), /이미 XP/)
})

test('auth and stale content errors have distinct messages', async () => {
  for (const [status, expected] of [[401, 'AUTH_REQUIRED'], [409, 'REJECTED'], [422, 'REJECTED'], [503, 'ERROR']]) {
    const controller = createRewardController({ submit: async () => { throw Object.assign(new Error('새로고침'), { status }) },
      onResult: () => {}, onBalance: () => assert.fail() })
    assert.equal((await controller.send({})).status, expected)
  }
})
