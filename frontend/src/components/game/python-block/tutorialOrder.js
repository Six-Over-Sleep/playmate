import { isOrderOf, sameOrder } from './blockOrder.js'
import { lessons } from './tutorialData.js'

export function checkOrder({ blocks, feedback }, order) {
  // every가 건너뛰는 빈 슬롯도 누락된 블록으로 검사한다.
  if (!Array.isArray(order) || !isOrderOf([...order], blocks)) {
    return '블록 구성이 맞지 않아요. 처음부터 다시 실습해주세요.'
  }
  const ids = blocks.map(({ id }) => id)
  if (sameOrder(order, ids)) return ''
  const [start, action, body] = ids.map((id) => order.indexOf(id))
  if (blocks.length === 3) {
    if (body === 0) return feedback[2]
    return feedback[start > action ? 0 : 1]
  }
  if (body !== action + 1) return feedback[0]
  return feedback[start > action ? 1 : 2]
}

export function tutorialState(step = 0, completed = 0) {
  return { step, completed, order: lessons[step]?.initial ?? [], solved: false, feedback: '' }
}

export function tutorialReducer(state, action) {
  const { step, completed, solved } = state
  if (action.type === 'restart') return tutorialState()
  if (!lessons[step]) return state
  if (action.type === 'next' && solved) return tutorialState(step + 1, completed + 1)
  if (solved) return state
  switch (action.type) {
    case 'skip': return tutorialState(step + 1, completed)
    case 'move': return { ...state, order: action.order, feedback: '' }
    case 'check': {
      const feedback = checkOrder(lessons[step], state.order)
      return { ...state, feedback, solved: !feedback }
    }
    default: return state
  }
}
