/**
 * CODE RUNNER(이슈 #292) 게임 규칙. React·번들러와 무관한 순수 함수라 node --test 로 검증한다.
 * 문제·맵·구간·정답 결과표는 shared/codeRunnerBank.json 에 있고, 여기서는 결과표를 찾기만 한다(Python 실행 없음).
 */

export const DIRECTIONS = {
  up: { delta: [-1, 0], label: '위로' },
  down: { delta: [1, 0], label: '아래로' },
  left: { delta: [0, -1], label: '왼쪽으로' },
  right: { delta: [0, 1], label: '오른쪽으로' },
}

const INT_PATTERN = /^-?\d+$/
const BLANK = '▢'
const KEYWORDS = new Set(['if', 'elif', 'else', 'for', 'in', 'while', 'break', 'continue', 'and', 'or', 'not', 'True', 'False'])
const TOKEN = /("[^"]*")|(\b\d+\b)|(\b[A-Za-z_]\w*\b)|(▢)/g

const RUNTIME_MESSAGES = {
  ZeroDivisionError: 'ZeroDivisionError: 0으로 나눌 수 없어요',
  IndexError: 'IndexError: 리스트 범위를 벗어났어요',
  ValueError: 'ValueError: 사용할 수 없는 값이에요',
  TypeError: 'TypeError: 계산할 수 없는 값이에요',
}

/** 맵 문자열(S 시작, E 출구, # 벽)을 좌표로 바꾸고, 구간마다 도착해야 하는 칸을 계산한다. */
export function parseLevel(level) {
  const n = level.map.length
  let start = null
  let exit = null
  level.map.forEach((row, r) => [...row].forEach((ch, c) => {
    if (ch === 'S') start = [r, c]
    if (ch === 'E') exit = [r, c]
  }))
  const targets = []
  let pos = start
  for (const [dir, steps] of level.segments) {
    const [dr, dc] = DIRECTIONS[dir].delta
    pos = [pos[0] + dr * steps, pos[1] + dc * steps]
    targets.push(pos)
  }
  return { n, start, exit, targets }
}

export const isWall = (level, [r, c]) => {
  const n = level.map.length
  return r < 0 || c < 0 || r >= n || c >= n || level.map[r][c] === '#'
}

/** 현재 칸에서 steps칸 이동. 벽을 만나면 그 직전까지만 간다. 정수가 아니거나 0 이하면 움직이지 않는다. */
export function simulate(level, from, dir, steps, integer = true) {
  const [dr, dc] = DIRECTIONS[dir].delta
  const count = integer && Number.isInteger(steps) && steps > 0 ? steps : 0
  const path = []
  let pos = from
  for (let i = 0; i < count; i += 1) {
    const next = [pos[0] + dr, pos[1] + dc]
    if (isWall(level, next)) return { path, bump: true }
    pos = next
    path.push(pos)
  }
  return { path, bump: false }
}

/** 구간마다 칸 수가 맞는 문제를 겹치지 않게 랜덤으로 하나씩 뽑는다. */
export function pickProblems(level, random = Math.random) {
  const used = new Set()
  return level.segments.map(([, steps]) => {
    const pool = level.problems.filter(p => p.steps === steps && !used.has(p.id))
    const problem = pool[Math.floor(random() * pool.length)]
    used.add(problem.id)
    return problem
  })
}

/** 사용자가 친 값을 결과표 키로 맞춘다. 따옴표·공백은 무시하고 정수는 03 → 3 처럼 정리한다. */
export function normalizeAnswer(problem, raw) {
  const value = String(raw ?? '').trim().replace(/['"\s]/g, '')
  if (problem.kind === 'int' && INT_PATTERN.test(value)) return String(Number(value))
  return value
}

const describe = (candidates, kind) => (kind === 'int'
  ? `${candidates[0]}부터 ${candidates.at(-1)}까지의 정수`
  : `${candidates.join(', ')} 중 하나`)

/**
 * 빈칸 값으로 실행한 결과.
 * - syntax: 형식이 틀림(하트 그대로)
 * - runtime: 실행 중 오류(하트 1개)
 * - move: steps 만큼 이동 (정수가 아니면 움직이지 못함)
 */
export function evaluate(problem, raw, candidates) {
  const answer = normalizeAnswer(problem, raw)
  const allowed = candidates[problem.kind]
  if (!answer) return { type: 'syntax', message: '빈칸을 먼저 채워 주세요.' }
  if (problem.kind === 'int' && !INT_PATTERN.test(answer)) {
    return { type: 'syntax', message: 'SyntaxError: 정수를 넣어 주세요' }
  }
  if (!allowed.includes(answer)) {
    return { type: 'syntax', message: `이 빈칸에는 ${describe(allowed, problem.kind)}를 넣어 주세요` }
  }
  const outcome = problem.outcomes[answer]
  const line = problem.lines.find(l => l.includes(BLANK)).trim().replace(BLANK, answer)
  if (outcome.err) {
    return { type: 'runtime', answer, message: RUNTIME_MESSAGES[outcome.err] || outcome.err }
  }
  // JSON에서는 Python 실수 4.0 이 4 로 읽히므로 정수 여부는 결과표의 키(int / float)로 판단한다.
  const integer = outcome.int !== undefined
  const steps = integer ? outcome.int : outcome.float
  return { type: 'move', answer, steps, integer, log: `${line}\nsteps  →  ${formatSteps(steps, integer)}` }
}

export const formatSteps = (v, integer = true) => {
  if (integer) return String(v)
  return Number.isInteger(v) ? `${v}.0` : String(Number(v.toFixed(3)))
}

/** 이동 결과 판정: 정답 / 벽 충돌 / 정수 아님 / 목표 미도달 */
export function judge(simulation, integer, from, target) {
  const last = simulation.path.at(-1) || from
  if (simulation.bump) return 'bump'
  if (!integer) return 'not-integer'
  return last[0] === target[0] && last[1] === target[1] ? 'correct' : 'missed'
}

/** 코드 한 줄을 색칠용 토큰으로 나눈다. 빈칸(▢)은 blank 토큰이 된다. */
export function tokenize(line) {
  const tokens = []
  let last = 0
  for (const m of line.matchAll(TOKEN)) {
    if (m.index > last) tokens.push({ type: 'plain', text: line.slice(last, m.index) })
    const [text, str, num, word, blank] = m
    let type = 'plain'
    if (str) type = 'string'
    else if (num) type = 'number'
    else if (blank) type = 'blank'
    else if (word && KEYWORDS.has(word)) type = 'keyword'
    else if (word && line[m.index + text.length] === '(') type = 'function'
    tokens.push({ type, text })
    last = m.index + text.length
  }
  if (last < line.length) tokens.push({ type: 'plain', text: line.slice(last) })
  return tokens
}

/** 클리어 요청 본문: 구간 순서대로 (문제 ID, 정답으로 인정된 값). */
export const clearPayload = (difficulty, solved) => ({
  difficulty,
  answers: solved.map(({ id, answer }) => ({ problem_id: id, answer })),
})
