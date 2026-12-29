import assert from 'node:assert/strict'
import test from 'node:test'
import { lessons } from './tutorialData.js'
import { checkOrder, tutorialReducer, tutorialState } from './tutorialOrder.js'
import { parseView, viewUrl } from './views.js'

function permutations(ids) {
  if (!ids.length) return [[]]
  return ids.flatMap((id) => permutations(ids.filter((other) => other !== id)).map((tail) => [id, ...tail]))
}

for (const [step, lesson] of lessons.entries()) {
  const ids = lesson.blocks.map((block) => block.id)
  test(`튜토리얼 ${step + 1}단계의 모든 배열과 필수 선후 관계`, () => {
    const orders = permutations(ids)
    assert.equal(orders.length, step === 0 ? 6 : 24)
    assert.ok(checkOrder(lesson, lesson.initial))
    for (const order of orders) {
      const [init, action, body, output] = ids.map((id) => order.indexOf(id))
      // 초기화 후 누적하고 출력. if/for 본문은 헤더 바로 다음이어야 한다.
      const valid = init < action && (step === 0 ? action < body : body === action + 1 && body < output)
      const message = checkOrder(lesson, order)
      if (valid) assert.equal(message, '')
      else assert.ok(lesson.feedback.includes(message))
    }
  })

  test(`튜토리얼 ${step + 1}단계의 잘못된 입력 거부`, () => {
    const missing = ids.slice()
    delete missing[1]
    for (const order of [null, [], missing, ids.slice(1), [...ids, ids[0]], [ids[1], ...ids.slice(1)], ['unknown', ...ids.slice(1)]]) {
      assert.ok(checkOrder(lesson, order))
    }
  })
}

test('튜토리얼은 이전 피드백을 지우고 중복 확인과 건너뛰기를 성공 수에서 제외한다', () => {
  let state = tutorialState()
  const send = (type, order) => { state = tutorialReducer(state, { type, order }) }
  for (let step = 0; step < lessons.length; step++) {
    assert.equal(state.feedback, '')
    send('check')
    assert.ok(state.feedback)
    if (step === 1) {
      send('skip')
      continue
    }
    send('move', lessons[step].blocks.map(({ id }) => id))
    assert.equal(state.feedback, '')
    send('check')
    assert.ok(state.solved)
    const solved = state
    send('check')
    send('skip')
    assert.equal(state, solved)
    send('next')
  }
  assert.equal(state.completed, 2)
  assert.equal(state.step, 3)
  send('restart')
  assert.deepEqual(state, tutorialState())
})

test('실습 주소에는 경기와 단계 정보를 복원하지 않는다', () => {
  assert.deepEqual(parseView('?view=tutorial&run=1&step=3'), { view: 'tutorial' })
  assert.equal(viewUrl('tutorial'), '/growth/game/python-block?view=tutorial')
})
