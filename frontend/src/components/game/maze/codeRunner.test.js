import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { test } from 'node:test'

import {
  clearPayload, evaluate, judge, normalizeAnswer, parseLevel, pickProblems, simulate, tokenize,
} from './codeRunner.js'

const bank = JSON.parse(readFileSync(new URL('../../../../../shared/codeRunnerBank.json', import.meta.url), 'utf8'))
const levels = Object.entries(bank.levels)

/** 정답만 넣어 처음부터 끝까지 플레이한다. */
function playPerfect(level, problems) {
  const { start, targets } = parseLevel(level)
  let pos = start
  return problems.map((problem, i) => {
    const result = evaluate(problem, problem.ans, bank.candidates)
    const sim = simulate(level, pos, level.segments[i][0], result.steps, result.integer)
    const verdict = judge(sim, result.integer, pos, targets[i])
    pos = sim.path.at(-1) || pos
    return verdict
  })
}

test('every level ends at the exit and can be cleared with the representative answers', () => {
  for (const [, level] of levels) {
    const { exit, targets } = parseLevel(level)
    assert.deepEqual(targets.at(-1), exit)
    for (let round = 0; round < 20; round += 1) {
      assert.deepEqual(playPerfect(level, pickProblems(level)), level.segments.map(() => 'correct'))
    }
  }
})

test('picked problems match each segment length and never repeat in one run', () => {
  for (const [, level] of levels) {
    const picked = pickProblems(level)
    assert.deepEqual(picked.map(p => p.steps), level.segments.map(([, s]) => s))
    assert.equal(new Set(picked.map(p => p.id)).size, picked.length)
  }
})

test('every accepted answer reaches the same cell as the representative answer', () => {
  for (const [, level] of levels) {
    for (const problem of level.problems) {
      for (const answer of problem.accepted) {
        const result = evaluate(problem, answer, bank.candidates)
        assert.equal(result.type, 'move')
        assert.equal(result.steps, problem.steps)
        assert.equal(result.integer, true)
      }
    }
  }
})

const byId = id => levels.flatMap(([, l]) => l.problems).find(p => p.id === id)

test('answers are normalized before lookup', () => {
  assert.equal(normalizeAnswer(byId('B07'), ' 03 '), '3')
  assert.equal(normalizeAnswer(byId('B01'), '"+"'), '+')
  assert.equal(evaluate(byId('B07'), '03', bank.candidates).steps, 4)
})

test('syntax mistakes cost no heart, runtime errors do', () => {
  assert.equal(evaluate(byId('B07'), '', bank.candidates).type, 'syntax')
  assert.equal(evaluate(byId('B07'), 'abc', bank.candidates).type, 'syntax')
  assert.equal(evaluate(byId('B07'), '999', bank.candidates).type, 'syntax')
  assert.equal(evaluate(byId('B01'), '3', bank.candidates).type, 'syntax')
  assert.equal(evaluate(byId('B11'), '0', bank.candidates).type, 'runtime') // 9 // 0
  assert.equal(evaluate(byId('A18'), '1', bank.candidates).type, 'runtime') // [7, 8, 9].index(1)
})

test('wrong answers move the hero and are judged as bump, missed or not-integer', () => {
  const [, beginner] = levels[0]
  const { start, targets } = parseLevel(beginner)
  const short = simulate(beginner, start, 'right', 2)
  assert.equal(judge(short, true, start, targets[0]), 'missed')
  const far = simulate(beginner, start, 'right', 9)
  assert.equal(far.bump, true)
  assert.equal(judge(far, true, start, targets[0]), 'bump')
  // 8 / 2 = 4.0: JSON에서 4로 읽혀도 실수 결과라 움직이지 못하고, 서버도 정답으로 인정하지 않는다.
  const half = evaluate(byId('B03'), '/', bank.candidates)
  assert.equal(half.integer, false)
  assert.match(half.log, /steps {2}→ {2}4\.0$/)
  const halfMove = simulate(beginner, start, 'right', half.steps, half.integer)
  assert.deepEqual(halfMove.path, [])
  assert.equal(judge(halfMove, half.integer, start, targets[0]), 'not-integer')
  assert.equal(byId('B03').accepted.includes('/'), false)
  assert.deepEqual(simulate(beginner, start, 'right', -3).path, [])
})

test('tokenize colors code without losing characters', () => {
  const line = 'if score ▢ 60 and len("hi") > 1:'
  const tokens = tokenize(line)
  assert.equal(tokens.map(t => t.text).join(''), line)
  const types = Object.fromEntries(tokens.filter(t => t.type !== 'plain').map(t => [t.text, t.type]))
  assert.deepEqual(types, { if: 'keyword', '▢': 'blank', 60: 'number', and: 'keyword', len: 'function', '"hi"': 'string', 1: 'number' })
})

test('clear payload lists problems in segment order', () => {
  assert.deepEqual(clearPayload('BEGINNER', [{ id: 'B01', answer: '+' }, { id: 'B09', answer: '8' }]), {
    difficulty: 'BEGINNER',
    answers: [{ problem_id: 'B01', answer: '+' }, { problem_id: 'B09', answer: '8' }],
  })
})
