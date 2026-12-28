// 블록 순서는 공개 ID 배열 하나로만 관리한다. 화면 표시와 제출이 같은 배열을 쓰므로 어긋날 수 없다.

/** from 위치의 블록을 to 위치로 옮긴 새 배열. 범위를 벗어나거나 변화가 없으면 같은 배열을 돌려준다. */
export function moveBlock(order, from, to) {
  if (!Number.isInteger(from) || !Number.isInteger(to)) return order
  if (from < 0 || from >= order.length) return order
  const target = Math.min(order.length - 1, Math.max(0, to))
  if (target === from) return order
  const next = [...order]
  const [id] = next.splice(from, 1)
  next.splice(target, 0, id)
  return next
}

export const sameOrder = (a, b) =>
  Array.isArray(a) && Array.isArray(b) && a.length === b.length && a.every((id, index) => id === b[index])

/** 서버가 준 블록과 정확히 같은 구성(중복·누락 없음)인지 확인한다. */
export function isOrderOf(order, blocks) {
  if (!Array.isArray(order) || order.length !== blocks.length) return false
  const ids = new Set(blocks.map((block) => block.id))
  return order.every((id) => typeof id === 'string' && ids.delete(id))
}

/** 끌고 있는 블록을 뺀 나머지 블록의 세로 중앙값으로 놓일 위치를 구한다. */
export const dropIndex = (centers, y) => centers.filter((center) => center < y).length

/** 블록 전체에 서버가 준 들여쓰기(1단계 = 공백 4칸)를 적용한 표시용 코드. 블록 안의 공백·줄바꿈은 그대로 둔다. */
export function indentedCode({ indent, code }) {
  const prefix = '    '.repeat(indent)
  return code.split('\n').map((line) => (line ? prefix + line : line)).join('\n')
}
