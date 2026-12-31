// 실제 화면 컴포넌트와 공통 게임 페이지를 이미 설치된 Vite SSR과 react-dom/server로 렌더링해 확인한다.
// 환경 파일은 읽지 않는다(envDir: false, configFile: false). 브라우저 화면 검증은 별도 체크리스트로 한다.
import assert from 'node:assert/strict'
import { rm } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { after, before, test } from 'node:test'
import { fileURLToPath } from 'node:url'

import { createElement } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { MemoryRouter } from 'react-router-dom'
import { createServer } from 'vite'

const DIR = '/src/components/game/python-block'
const CACHE = join(tmpdir(), `code-shuffle-vite-${process.pid}`)
let vite
const load = (path) => vite.ssrLoadModule(path)

before(async () => {
  vite = await createServer({
    root: fileURLToPath(new URL('../../../../', import.meta.url)),
    configFile: false,
    envDir: false,
    cacheDir: CACHE,
    logLevel: 'error',
    appType: 'custom',
    server: { middlewareMode: true, watch: null, ws: false, hmr: false },
    optimizeDeps: { noDiscovery: true, include: [] },
    oxc: { jsx: { runtime: 'automatic' } },
  })
})
after(async () => {
  await vite?.close()
  await rm(CACHE, { recursive: true, force: true })
})

const html = (type, props) => renderToStaticMarkup(createElement(type, props))

test('공식 가이드와 연습 힌트는 접힌 채 시작하고 미리 조회하지 않는다', async () => {
  const { PlayView } = await load(`${DIR}/PlayScreen.jsx`)
  const { codeShuffleApi } = await load(`${DIR}/codeShuffleApi.js`)
  const original = codeShuffleApi.hint
  let calls = 0
  codeShuffleApi.hint = () => { calls++ }
  try {
    for (const ranked of [true, false, null]) {
      const markup = html(PlayView, {
        state: playState({ run: { ...RUN, is_ranked: ranked } }), controller: controllerOf(),
      })
      assert.equal(markup.includes('기본 풀이 가이드'), ranked === true)
      assert.equal(markup.includes('1단계 힌트 보기'), ranked === false)
      assert.equal(markup.includes('aria-expanded="false"'), ranked !== null)
      assert.doesNotMatch(markup, /2단계 풀이 방향/)
    }
    assert.equal(calls, 0)
  } finally {
    codeShuffleApi.hint = original
  }
})

test('힌트는 인증된 no-store GET으로 요청한 경기와 단계만 전송한다', async () => {
  const { codeShuffleApi } = await load(`${DIR}/codeShuffleApi.js`)
  const original = globalThis.fetch
  globalThis.fetch = async (url, options) => {
    assert.match(String(url), /\/api\/gamezone\/python-block\/runs\/9\/hints\?level=2$/)
    assert.equal(options.method ?? 'GET', 'GET')
    assert.equal(options.credentials, 'include')
    assert.equal(options.cache, 'no-store')
    assert.ok(options.signal)
    return new Response('{}')
  }
  try {
    await codeShuffleApi.hint(9, 2, new AbortController().signal)
  } finally {
    globalThis.fetch = original
  }
})
const at = (url, type, props) =>
  renderToStaticMarkup(createElement(MemoryRouter, { initialEntries: [url] }, createElement(type, props)))
const ready = (data) => ({ data, error: null, loading: false, reload() {} })
const failed = (message) => ({ data: null, error: { message }, loading: false, reload() {} })
const text = (markup) => markup.replace(/<[^>]+>/g, ' ').replace(/\s+/g, ' ')
/** 문법 강조용 span만 걷어낸 마크업. 공백과 이스케이프된 문자는 그대로 비교할 수 있다. */
const withoutSpans = (markup) => markup.replace(/<\/?span[^>]*>/g, '')
/** 훅이 없는 화면 함수가 만든 요소 트리에서 글자가 일치하는 버튼을 찾는다. */
function findButton(node, label) {
  if (!node || typeof node !== 'object') return null
  if (Array.isArray(node)) {
    for (const child of node) {
      const found = findButton(child, label)
      if (found) return found
    }
    return null
  }
  const flat = (value) => (Array.isArray(value) ? value.map(flat).join('') : typeof value === 'string' || typeof value === 'number' ? String(value) : '')
  if (node.type === 'button' && flat(node.props.children) === label) return node
  return findButton(node.props?.children, label)
}

const CONFIG = {
  available: true, can_start: true, reason: null, reason_message: null, xp_available: true, xp_reason: null,
  score_policy_version: 1, max_attempts: 3, daily_xp_limit: 150,
  difficulties: [
    { difficulty: 'EASY', time_limit_ms: 60_000, xp_amount: 10, problem_count: 11 },
    { difficulty: 'NORMAL', time_limit_ms: 120_000, xp_amount: 20, problem_count: 12 },
    { difficulty: 'HARD', time_limit_ms: 180_000, xp_amount: 30, problem_count: 7 },
  ],
}
const STATS = {
  finished_count: 0, cleared_count: 0, failed_count: 0, expired_count: 0, abandoned_count: 0, clear_rate: 0, best_score: null,
  fastest_clear_ms: null, submission_count: 0, correct_submission_count: 0, submission_accuracy: 0, xp_awarded: 0,
}
const RECORDS = {
  difficulty: 'ALL', mode: 'ALL', score_policy_version: 1,
  summary: { all: STATS, ranked: { ...STATS, total_score: 0 }, practice: STATS },
  progress: {
    available: true, reason: null, reason_message: null,
    difficulties: [
      { difficulty: 'EASY', active_count: 11, attempted_count: 4, cleared_count: 3, remaining_count: 7 },
      { difficulty: 'NORMAL', active_count: 12, attempted_count: 12, cleared_count: 9, remaining_count: 0 },
      { difficulty: 'HARD', active_count: 7, attempted_count: 0, cleared_count: 0, remaining_count: 7 },
    ],
  },
  runs: { items: [], total: 0, limit: 20, offset: 0 },
}
const RANKINGS = { difficulty: 'ALL', score_policy_version: 1, total_participants: 0, items: [], me: null }
const BLOCKS = [
  { id: 'aaaaaaaaaaaa', indent: 0, code: 'for n in [1, 2]:' },
  { id: 'bbbbbbbbbbbb', indent: 1, code: 'if n &gt; 1:\n    print("a  b")'.replace('&gt;', '>') },
]
const RUN = {
  run_id: 31, difficulty: 'NORMAL', is_ranked: true, run_status: 'RUNNING', attempts_used: 1, max_attempts: 3, remaining_attempts: 2,
  time_limit_ms: 120_000, started_at: '2026-12-21T00:00:00Z', deadline_at: '2026-12-21T00:02:00Z', server_now: '2026-12-21T00:00:30Z',
  remaining_ms: 90_000, finished_at: null, score: null, xp_status: null, xp_awarded: 0,
  problem: { problem_id: 'p1', difficulty: 'NORMAL', topic: 'loop', title: '큰 수 출력', description: '1보다 큰 수를 확인해요.', blocks: BLOCKS },
}
const startProps = (patch = {}) => ({
  config: ready(CONFIG), current: ready({ run: null, expired_run_id: null }), records: ready(RECORDS), rankings: ready(RANKINGS),
  difficulty: 'EASY', starting: false, message: '', go() {}, onSelect() {}, onStart() {}, ...patch,
})

test('튜토리얼은 현재 경기가 없다고 확인된 경우에만 시작할 수 있다', async () => {
  const { StartView } = await load(`${DIR}/StartScreen.jsx`)
  const moves = []
  const button = (props) => findButton(StartView(startProps(props)), '튜토리얼 시작')
  for (const patch of [
    { starting: true }, { current: ready({ run: RUN }) }, { current: failed('조회 실패') },
    { current: { ...ready({ run: null }), loading: true } }, { current: ready({}) },
  ]) assert.equal(button(patch).props.disabled, true)
  const entry = button({ go: (name) => moves.push(name) })
  assert.equal(entry.props.disabled, false)
  entry.props.onClick()
  assert.deepEqual(moves, ['tutorial'])
})

test('튜토리얼은 진입 확인 전 블록을 숨기고 실습 중 경기 버튼을 제공하지 않는다', async () => {
  const { default: TutorialScreen } = await load(`${DIR}/TutorialScreen.jsx`)
  assert.equal(html(TutorialScreen, { active: false }), '')
  const markup = html(TutorialScreen, { active: true })
  assert.equal((markup.match(/data-block=/g) ?? []).length, 3)
  assert.match(markup, /순서 확인/)
  assert.match(markup, /aria-live="polite"/)
  assert.doesNotMatch(markup, /정답 제출|포기하기|role="timer"|XP/)
})

test('게임존: Code Shuffle 카드는 하나뿐이고 다른 게임 카드는 그대로다', async () => {
  const { default: GamePage } = await load('/src/components/game/GamePage.jsx')
  const markup = at('/growth/game', GamePage, {})
  assert.equal(markup.match(/<article/g).length, 6)
  assert.equal(markup.match(/Code Shuffle/g).length, 1)
  assert.match(markup, /Python 코드 블록을 올바른 순서로 배열하는 게임/)
  for (const title of ['파이썬 타자 게임', '미로찾기', '리눅스 게임', 'IT 상식 퀴즈', '실시간 코딩 배틀']) assert.ok(markup.includes(title), title)
  const rankings = at('/growth/game/rankings', GamePage, { tab: 'rankings' })
  assert.match(rankings, /<h1>게임 랭킹<\/h1>/)
  assert.match(rankings, /기록을 불러오는 중/)

  const history = at('/growth/game/history', GamePage, { tab: 'history' })
  assert.match(history, /<h1>나의 게임 기록<\/h1>/)
  assert.match(history, /기록을 불러오는 중/)
})

test('게임존: 연결된 게임은 로딩하고 미등록 게임은 기존 안내를 유지한다', async () => {
  const { default: GamePlayPage } = await load('/src/components/game/GamePlayPage.jsx')
  assert.doesNotMatch(at('/growth/game/python-block', GamePlayPage, { gameId: 'python-block' }), /게임 개발 중/)
  assert.doesNotMatch(at('/growth/game/maze', GamePlayPage, { gameId: 'maze' }), /게임 개발 중/)
  assert.doesNotMatch(at('/growth/game/it-quiz', GamePlayPage, { gameId: 'it-quiz' }), /게임 개발 중/)
  assert.match(at('/growth/game/not-developed', GamePlayPage, { gameId: 'not-developed' }), /게임 개발 중/)
})

test('주소의 view에 맞는 화면을 연다', async () => {
  const { default: Game } = await load(`${DIR}/index.jsx`)
  const base = '/growth/game/python-block'
  assert.match(at(base, Game), /<h1>Code Shuffle<\/h1>/)
  assert.match(at(`${base}?view=play`, Game), /경기를 불러오는 중/)
  assert.match(at(`${base}?view=play&run=3`, Game), /경기를 불러오는 중/)
  assert.match(at(`${base}?view=result&run=3`, Game), /결과를 불러오는 중/)
  assert.match(at(`${base}?view=records`, Game), /<h1>내 기록<\/h1>/)
  assert.match(at(`${base}?view=rankings`, Game), /<h1>랭킹<\/h1>/)
})

test('시작 화면: 서버 값으로 난이도·진행률·XP를 보여주고 선택과 시작은 클릭했을 때만 일어난다', async () => {
  const { StartView } = await load(`${DIR}/StartScreen.jsx`)
  const markup = html(StartView, startProps())
  const shown = text(markup)
  for (const part of ['1분', '2분', '3분', '11문제', '10 XP', '30 XP', '성공 3 · 공식 도전 7 문제 남음', '최대 3 번', '하루 150 XP', '미참여']) {
    assert.ok(shown.replace(/ /g, '').includes(part.replace(/ /g, '')), part)
  }
  assert.match(markup, /aria-pressed="true"[^>]*><strong>EASY/)

  const calls = []
  const tree = StartView(startProps({ onStart: () => calls.push('start') }))
  assert.deepEqual(calls, [])
  findButton(tree, 'EASY 시작하기').props.onClick()
  assert.deepEqual(calls, ['start'])

  assert.equal(findButton(StartView(startProps({ starting: true })), '시작하는 중...').props.disabled, true)
  assert.match(html(StartView, startProps({ difficulty: 'NORMAL' })), /연습으로 시작돼요/)
})

test('시작 화면: 진행 중 경기가 있으면 이어하기만 열리고 새 시작과 자동 포기는 없다', async () => {
  const { StartView } = await load(`${DIR}/StartScreen.jsx`)
  const moves = []
  const tree = StartView(startProps({ current: ready({ run: RUN, expired_run_id: null }), go: (...args) => moves.push(args) }))
  assert.equal(findButton(tree, 'EASY 시작하기').props.disabled, true)
  findButton(tree, '이어하기').props.onClick()
  assert.deepEqual(moves, [['play', { runId: 31 }]])
  assert.match(html(StartView, startProps({ current: ready({ run: null, expired_run_id: 8 }) })), /시간 초과로 끝났어요/)
})

test('시작 화면: 비공개·준비 오류·네트워크 오류·XP만 불가 상태', async () => {
  const { StartView } = await load(`${DIR}/StartScreen.jsx`)
  for (const [reason, pattern] of [['GAME_NOT_PUBLISHED', /아직 공개되지 않은 게임/], ['BANK_INVALID', /문제를 불러오지 못해/], ['SCHEMA_MISSING', /게임을 준비하고 있어요/]]) {
    const props = startProps({ config: ready({ ...CONFIG, can_start: false, reason, reason_message: '내부 사유' }) })
    assert.match(html(StartView, props), pattern)
    assert.doesNotMatch(html(StartView, props), /내부 사유/)
    assert.equal(findButton(StartView(props), 'EASY 시작하기').props.disabled, true)
  }
  assert.match(html(StartView, startProps({ config: failed('서버와 연결하지 못했어요.') })), /다시 시도/)
  assert.match(html(StartView, startProps({ records: failed('x'), rankings: failed('x') })), /기록을 불러올 수 없어요/)

  const noXp = { ...CONFIG, xp_available: false, daily_xp_limit: null, difficulties: CONFIG.difficulties.map((item) => ({ ...item, xp_amount: null })) }
  const props = startProps({ config: ready(noXp) })
  assert.match(html(StartView, props), /게임과 기록은 이용할 수 있어요/)
  assert.equal(findButton(StartView(props), 'EASY 시작하기').props.disabled, false)
})

const controllerOf = (patch = {}) => ({
  remaining: () => 90_000, canEdit: () => true, canSubmit: () => true, move: () => true,
  submit() {}, resend() {}, abandon() {}, check() {}, ...patch,
})
const playState = (patch = {}) => ({
  phase: 'playing', run: RUN, order: ['bbbbbbbbbbbb', 'aaaaaaaaaaaa'], expired: false, busy: null, pending: null,
  needsCheck: false, lastWrong: null, feedback: null, ...patch,
})

test('플레이 화면: 현재 순서대로 코드의 공백과 들여쓰기를 보존해 보여준다', async () => {
  const { PlayView } = await load(`${DIR}/PlayScreen.jsx`)
  const markup = html(PlayView, { state: playState(), controller: controllerOf(), confirming: false, setConfirming() {}, notice: '' })
  assert.ok(withoutSpans(markup).includes('<pre><code>    if n &gt; 1:\n        print(&quot;a  b&quot;)</code></pre>'))
  assert.ok(markup.indexOf('data-block="bbbbbbbbbbbb"') < markup.indexOf('data-block="aaaaaaaaaaaa"'))
  assert.match(markup, /공식 도전/)
  assert.match(markup, /1:30/)
  assert.match(markup, /aria-label="1번째 블록 위로 이동"/)
  assert.doesNotMatch(markup, /textarea|contenteditable|정답 코드/i)
})

test('플레이 화면: 블록을 옮겨도 ID와 코드가 함께 움직이고 HTML 모양의 코드는 글자로만 보인다', async () => {
  const { PlayView } = await load(`${DIR}/PlayScreen.jsx`)
  const blocks = [
    { id: 'aaaaaaaaaaaa', indent: 0, code: 'x = "<img src=q onerror=alert(1)>"' },
    { id: 'bbbbbbbbbbbb', indent: 1, code: 'return x' },
    { id: 'cccccccccccc', indent: 0, code: '# </code><script>' },
  ]
  const run = { ...RUN, problem: { ...RUN.problem, blocks } }
  const codes = { aaaaaaaaaaaa: 'x = &quot;&lt;img src=q onerror=alert(1)&gt;&quot;', bbbbbbbbbbbb: '    return x', cccccccccccc: '# &lt;/code&gt;&lt;script&gt;' }
  for (const order of [['aaaaaaaaaaaa', 'bbbbbbbbbbbb', 'cccccccccccc'], ['cccccccccccc', 'aaaaaaaaaaaa', 'bbbbbbbbbbbb']]) {
    const markup = html(PlayView, { state: playState({ run, order }), controller: controllerOf(), confirming: false, setConfirming() {}, notice: '' })
    assert.doesNotMatch(markup, /<img|<script/)
    const shown = [...withoutSpans(markup).matchAll(/data-block="(\w+)".*?<pre><code>(.*?)<\/code>/gs)].map(([, id, code]) => [id, code])
    assert.deepEqual(shown, order.map((id) => [id, codes[id]]))
  }
})

test('플레이 화면: 진행 바는 남은 시간 비율과 단계를 보여주고 제출·처리 상태는 한 영역에 둔다', async () => {
  const { PlayView } = await load(`${DIR}/PlayScreen.jsx`)
  const view = (left, state) => html(PlayView, {
    state: playState({ run: { ...RUN, time_limit_ms: 100_000 }, ...state }), confirming: false, setConfirming() {}, notice: '',
    controller: controllerOf({ remaining: () => left }),
  })
  assert.match(view(100_000), /data-level="normal"[^>]*><span style="transform:scaleX\(1\.0000\)"/)
  assert.match(view(30_000), /data-level="warning"[^>]*><span style="transform:scaleX\(0\.3000\)"/)
  assert.match(view(9_000), /10초 남았어요.*data-level="danger"[^>]*><span style="transform:scaleX\(0\.0900\)"/s)
  assert.match(view(50_000, { expired: true }), /0:00.*data-level="danger"[^>]*><span style="transform:scaleX\(0\.0000\)"/s)
  const markup = view(50_000, { feedback: { tone: 'info', text: '확인하고 있어요' } })
  const dock = markup.slice(markup.search(/class="[^"]*dock/))
  for (const part of ['확인하고 있어요', '포기하기', '정답 제출']) assert.ok(dock.includes(part), part)
  assert.ok(markup.lastIndexOf('data-block=') < markup.search(/class="[^"]*dock/), '제출 영역은 마지막 블록 뒤에 자리를 차지한다')
})

test('플레이 화면: 남은 제출 표시는 서버의 기회 수와 일치하고 마감 상태를 글자로 구분한다', async () => {
  const { PlayView } = await load(`${DIR}/PlayScreen.jsx`)
  const view = (left, remaining) => html(PlayView, {
    state: playState({ run: { ...RUN, remaining_attempts: remaining }, expired: left === 0 }),
    controller: controllerOf({ remaining: () => left }),
  })
  for (const remaining of [3, 2, 1, 0]) {
    const markup = view(11_000, remaining)
    assert.equal((markup.match(/data-available="true"/g) ?? []).length, remaining)
    assert.equal(markup.match(/data-available=/g).length, RUN.max_attempts)
    assert.doesNotMatch(markup, /마감 임박/)
  }
  assert.match(view(10_000, 1), /마감 임박.*0:10/)
  assert.match(view(0, 1), /시간 종료.*0:00/)
})

test('플레이 화면: 미확정 제출 복구 동안 이동 버튼과 추가 제출을 잠그고 요청 ID는 표시하지 않는다', async () => {
  const { PlayView } = await load(`${DIR}/PlayScreen.jsx`)
  const markup = html(PlayView, {
    state: playState({ pending: { requestId: 'private-request', order: [] }, busy: 'submit',
      feedback: { tone: 'info', text: '앞서 보낸 제출의 결과를 확인하고 있어요.' } }),
    controller: controllerOf({ canEdit: () => false, canSubmit: () => false }),
  })
  assert.match(markup, /앞서 보낸 제출.*disabled=""[^>]*>제출 결과 확인 중/)
  assert.doesNotMatch(markup, /private-request|>정답 제출</)
  for (const button of markup.match(/<button[^>]+data-control=[^>]+>/g)) assert.match(button, /disabled=""/)
})

test('플레이 화면: 제출 중·응답 유실·시간 종료·연습 표시', async () => {
  const { PlayView } = await load(`${DIR}/PlayScreen.jsx`)
  const view = (state, controller = {}) => html(PlayView, {
    state: playState(state), controller: controllerOf(controller), confirming: false, setConfirming() {}, notice: '',
  })
  const locked = { canEdit: () => false, canSubmit: () => false }
  const pending = { requestId: 'u', order: [] }
  assert.match(view({ busy: 'submit', pending }, locked), /<button[^>]*disabled=""[^>]*>제출하는 중/)
  assert.match(view({ pending }, locked), /<button type="button" class="pq-primary">같은 제출 다시 보내기/)
  const expired = view({ expired: true }, locked)
  assert.match(expired, /0:00/)
  assert.match(expired, /disabled=""[^>]*>정답 제출/)
  assert.match(view({ expired: true, needsCheck: true }, locked), /경기 상태 확인/)
  assert.match(view({}, { canSubmit: () => false }), /순서를 바꾼 뒤 제출/)
  assert.match(view({ run: { ...RUN, is_ranked: false } }), />연습</)
})

test('포기는 확인 창을 거쳐야 하고 확인 창을 닫으면 요청하지 않는다', async () => {
  const { PlayView, AbandonConfirm } = await load(`${DIR}/PlayScreen.jsx`)
  const events = []
  const props = {
    state: playState(), notice: '', setConfirming: (open) => events.push(open),
    controller: controllerOf({ abandon: () => events.push('abandon') }),
  }
  findButton(PlayView({ ...props, confirming: false }), '포기하기').props.onClick()
  assert.deepEqual(events, [true])

  const dialog = PlayView({ ...props, confirming: true }).props.children.at(-1)
  assert.equal(dialog.type, AbandonConfirm)
  dialog.props.onCancel()
  assert.deepEqual(events, [true, false])
  dialog.props.onConfirm()
  assert.deepEqual(events, [true, false, false, 'abandon'])
  assert.match(html(AbandonConfirm, dialog.props), /<dialog[^>]*>.*계속 풀기/s)
})

const RESULT = {
  run: { ...RUN, run_status: 'CLEARED', finished_at: '2026-12-21T00:00:41.500Z', score: 133, xp_status: 'AWARDED', xp_awarded: 20, attempts_used: 2 },
  attempts: [
    { attempt_no: 1, correct: false, order: ['bbbbbbbbbbbb', 'aaaaaaaaaaaa'] },
    { attempt_no: 2, correct: true, order: ['aaaaaaaaaaaa', 'bbbbbbbbbbbb'] },
  ],
  reveal: { solution: 'for n in [1, 2]:\n    pass', expected_output: '2\n', explanation: '<b>해설</b> 본문', answer_order: ['aaaaaaaaaaaa', 'bbbbbbbbbbbb'], accepted_answer_count: 2 },
}

test('결과 화면: 상태별 제목, 점수, XP, 정답, 해설, 제출 기록을 보여준다', async () => {
  const { ResultView } = await load(`${DIR}/ResultScreen.jsx`)
  const view = (run) => html(ResultView, { result: { ...RESULT, run: { ...RESULT.run, ...run } }, starting: false, message: '', go() {}, onRetry() {}, onNext() {} })
  const markup = view({})
  const plain = withoutSpans(markup)
  for (const part of ['정답이에요!', '133점', '41.5초', '20 XP를 받았어요', '2번째 제출', '모두 2가지', 'for n in [1, 2]:\n    pass']) assert.ok(plain.includes(part), part)
  assert.ok(markup.includes('&lt;b&gt;해설&lt;/b&gt;'), '해설은 HTML로 해석하지 않는다')
  assert.match(view({ run_status: 'FAILED' }), /제출 기회를 모두 썼어요/)
  assert.match(view({ run_status: 'EXPIRED' }), /시간이 끝났어요/)
  assert.match(view({ run_status: 'ABANDONED' }), /경기를 포기했어요/)
})

test('결과 화면: 종료 상태별 첫 행동과 제출 없는 경기의 정답 예시를 유지한다', async () => {
  const { ResultView } = await load(`${DIR}/ResultScreen.jsx`)
  for (const [run_status, label] of [
    ['CLEARED', '다음 문제'], ['FAILED', '같은 문제 다시 도전 (연습)'],
    ['EXPIRED', '같은 문제 다시 도전 (연습)'], ['ABANDONED', '게임 메인'],
  ]) {
    const result = { ...RESULT, run: { ...RESULT.run, run_status } }
    if (run_status === 'EXPIRED' || run_status === 'ABANDONED') result.attempts = []
    const markup = html(ResultView, { result })
    assert.equal(markup.match(/<button[^>]*>([^<]+)/)?.[1], label)
    assert.equal(markup.match(/class="pq-primary"/g)?.length, 1)
    assert.match(markup, /정답 블록 순서/)
    if (!result.attempts.length) assert.match(markup, /제출한 기록이 없어요/)
  }
})

test('결과 화면: 부분 지급만 실제 지급량을 강조하고 미지급 사유를 구분한다', async () => {
  const { ResultView } = await load(`${DIR}/ResultScreen.jsx`)
  for (const [xp_status, xp_awarded, reason] of [
    ['DAILY_LIMIT', 7, /한도에 도달해 7 XP/], ['DAILY_LIMIT', 0, /한도에 도달했어요/],
    ['INELIGIBLE', 0, /연습 경기는/], ['ALREADY', 0, /이미 받았어요/], ['UNAVAILABLE', 0, /지급할 수 없어요/],
  ]) {
    const run = { ...RESULT.run, xp_status, xp_awarded, is_ranked: xp_status !== 'INELIGIBLE' }
    const markup = html(ResultView, { result: { ...RESULT, run } })
    assert.match(markup, reason)
    assert.equal(markup.includes('data-awarded='), xp_awarded > 0)
    assert.ok(markup.includes(`<dd>${xp_awarded} XP</dd>`))
  }
})

test('결과 화면: 대표 예시와 순서가 달라도 서버 정답 판정을 표시하고 복습은 접어 둔다', async () => {
  const { ResultView } = await load(`${DIR}/ResultScreen.jsx`)
  const attempts = [{ ...RESULT.attempts[0], correct: true }]
  const markup = html(ResultView, { result: { ...RESULT, attempts } })
  assert.doesNotMatch(markup, /<pre\b[^>]*tabindex=/i)
  assert.match(markup, /1번째 제출 <strong data-correct="true">정답/)
  assert.doesNotMatch(markup, /<details[^>]* open|>오답</)
  assert.match(markup, /모두 2가지/)
})

test('결과 화면: 재도전은 연습으로 표시하고 시작하는 동안 다시 누를 수 없다', async () => {
  const { ResultView } = await load(`${DIR}/ResultScreen.jsx`)
  const calls = []
  const props = { result: RESULT, starting: false, message: '', go: (...args) => calls.push(args), onRetry: () => calls.push('retry'), onNext: () => calls.push('next') }
  const tree = ResultView(props)
  findButton(tree, '같은 문제 다시 도전 (연습)').props.onClick()
  findButton(tree, '다음 문제').props.onClick()
  findButton(tree, '내 기록 확인').props.onClick()
  findButton(tree, '게임 메인').props.onClick()
  assert.deepEqual(calls, ['retry', 'next', ['records'], ['start']])
  const busy = ResultView({ ...props, starting: true })
  assert.equal(findButton(busy, '같은 문제 다시 도전 (연습)').props.disabled, true)
  assert.equal(findButton(busy, '시작하는 중...').props.disabled, true)
})

const item = (run_id) => ({
  run_id, problem_id: 'p', difficulty: 'EASY', is_ranked: run_id % 2 === 0, run_status: 'FAILED', attempts_used: 3, score: 0,
  duration_ms: 30_000, xp_status: 'INELIGIBLE', xp_awarded: 0, finished_at: '2026-12-20T03:00:00Z', score_policy_version: 1,
})

test('시작 요약: 기록과 랭킹의 실패를 구분하고 정상 응답은 유지한다', async () => {
  const { StartView } = await load(`${DIR}/StartScreen.jsx`)
  const render = (patch) => text(html(StartView, startProps(patch)))
  const noRecords = render({ records: failed('x'), rankings: ready({ me: { rank: 51 } }) })
  assert.match(noRecords, /51위.*조회 실패.*기록 다시 시도/)
  assert.doesNotMatch(noRecords, /0점|0번|랭킹 다시 시도/)
  const noRank = render({ rankings: failed('x') })
  assert.match(noRank, /내 순위 조회 실패.*0점.*0번.*랭킹 다시 시도/)
  assert.doesNotMatch(noRank, /미참여|기록 다시 시도/)
})

test('시작 요약: 미참여·로딩·자료 없음과 큰 누적 점수를 구분한다', async () => {
  const { StartView } = await load(`${DIR}/StartScreen.jsx`)
  const render = (patch) => text(html(StartView, startProps(patch)))
  assert.match(render({ records: { loading: true } }), /미참여.*누적 공식 점수 조회 중/)
  assert.match(render({ records: ready(null) }), /누적 공식 점수 자료 없음/)
  const records = ready({ summary: { ranked: { total_score: 123456789012, cleared_count: 9876 } } })
  assert.match(render({ records, rankings: { loading: true } }), /내 순위 조회 중.*123,456,789,012점.*9,876번/)
})

test('기록 화면: 빈 기록은 허위 0점·0초 없이 보여준다', async () => {
  const { RecordsView } = await load(`${DIR}/RecordsScreen.jsx`)
  const markup = html(RecordsView, { records: ready(RECORDS), filters: { difficulty: 'ALL', mode: 'ALL', page: 1 }, pages: 1, go() {}, onChange() {} })
  assert.match(markup, /아직 끝낸 경기가 없어요/)
  assert.match(markup, /최고 점수<\/th><td>—<\/td><td>—<\/td><td>—/)
  assert.match(markup, /최단 클리어<\/th><td>—/)
  assert.match(markup, /이 목록에만 적용돼요/)
  assert.doesNotMatch(markup, /다음<\/button>/)
})

test('기록 화면: 페이지 이동은 필터를 유지하고 경기를 누르면 결과로 이동한다', async () => {
  const { RecordsView } = await load(`${DIR}/RecordsScreen.jsx`)
  const changes = []
  const moves = []
  const data = { ...RECORDS, runs: { items: [item(1), item(2)], total: 45, limit: 20, offset: 20 } }
  const props = { records: ready(data), filters: { difficulty: 'EASY', mode: 'RANKED', page: 2 }, pages: 3, go: (...args) => moves.push(args), onChange: (patch) => changes.push(patch) }
  const tree = RecordsView(props)
  findButton(tree, '다음').props.onClick()
  findButton(tree, '이전').props.onClick()
  assert.deepEqual(changes, [{ mode: 'RANKED', page: 3 }, { mode: 'RANKED', page: 1 }])
  assert.equal(findButton(RecordsView({ ...props, filters: { ...props.filters, page: 3 } }), '다음').props.disabled, true)
  const markup = html(RecordsView, props)
  assert.match(markup, /2 \/ 3/)
  assert.equal(markup.match(/제출 3번/g).length, 2)
})

test('랭킹 화면: 서버 순위(공동 순위 포함)를 그대로 쓰고 50위 밖의 내 순위를 따로 보여준다', async () => {
  const { RankingsView } = await load(`${DIR}/RankingsScreen.jsx`)
  const row = (rank, nickname, is_me = false) => ({ rank, nickname, total_score: 300, cleared_count: 2, best_score: 150, is_me })
  const view = (data) => html(RankingsView, { rankings: ready({ ...RANKINGS, ...data }), difficulty: 'ALL', go() {}, onChange() {} })
  const markup = view({ total_participants: 80, items: [row(1, '가'), row(1, '나'), row(3, '<i>다</i>')], me: row(77, '저', true) })
  assert.deepEqual([...markup.matchAll(/<tr><td>(\d+)<\/td>/g)].map((match) => match[1]), ['1', '1', '3'])
  assert.match(text(markup), /내 순위 77위 \/ 80명/)
  assert.ok(markup.includes('&lt;i&gt;다'))
  assert.match(view({}), /미참여/)
  assert.match(view({}), /아직 랭킹에 오른 회원이 없어요/)
})

test('기록: 연습 목록에서도 공식 요약을 유지하고 상세 통계와 모든 종료 상태를 제공한다', async () => {
  const { RecordsView } = await load(`${DIR}/RecordsScreen.jsx`)
  const ranked = { ...STATS, finished_count: 5, cleared_count: 4, clear_rate: 80, total_score: 511, best_score: 143, fastest_clear_ms: 12500 }
  const items = ['CLEARED', 'FAILED', 'EXPIRED', 'ABANDONED'].map((run_status, i) => ({ ...item(i + 1), is_ranked: false, run_status }))
  const data = { summary: { ...RECORDS.summary, ranked }, runs: { total: 4, items } }
  const markup = html(RecordsView, { records: ready(data), filters: { difficulty: 'ALL', mode: 'PRACTICE', page: 1 }, pages: 1 })
  assert.match(text(markup), /누적 공식 점수 511점 성공 4번 클리어율 80% 최고 점수 143점 최단 클리어 12.5초/)
  assert.equal(markup.match(/scope="row"/g).length, 10)
  for (const label of ['성공', '실패', '시간 초과', '포기']) assert.ok(text(markup).includes(`${label} EASY 연습`))
})

test('랭킹: 공동 1위가 세 명을 넘어도 같은 강조를 적용하고 서버의 본인 행을 표시한다', async () => {
  const { RankingsView } = await load(`${DIR}/RankingsScreen.jsx`)
  const items = [1, 1, 1, 1, 5].map((rank, i) => ({ rank, nickname: '같은 이름', total_score: 900 - rank, cleared_count: 8, best_score: 145, is_me: i === 3 }))
  const rankings = ready({ ...RANKINGS, items, total_participants: 120, me: items[3] })
  const markup = html(RankingsView, { rankings, difficulty: 'HARD' })
  assert.equal(markup.match(/data-top="true"/g).length, 4)
  assert.equal(markup.match(/data-me="true"/g).length, 1)
  assert.match(markup, />나<\/span>/)
  assert.match(text(markup), /내 순위 1위 \/ 120명 누적 점수 899점/)
})

test('기록과 랭킹: 오류와 로딩을 빈 데이터 또는 미참여로 대체하지 않는다', async () => {
  const { RecordsView } = await load(`${DIR}/RecordsScreen.jsx`)
  const { RankingsView } = await load(`${DIR}/RankingsScreen.jsx`)
  for (const request of [failed('조회 오류'), { loading: true }]) {
    for (const view of [RecordsView, RankingsView]) {
      const markup = html(view, { records: request, rankings: request, filters: { difficulty: 'ALL', mode: 'ALL', page: 1 }, difficulty: 'ALL' })
      assert.match(markup, request.loading ? /불러오는 중/ : /조회 오류.*다시 시도/)
      assert.doesNotMatch(markup, /미참여|0점|아직 끝낸 경기/)
    }
  }
})

test('API 모듈: 9개 API의 경로·메서드·본문이 백엔드 계약과 같다', async () => {
  const { codeShuffleApi, fetchMemberId } = await load(`${DIR}/codeShuffleApi.js`)
  const original = globalThis.fetch
  const calls = []
  globalThis.fetch = async (url, options = {}) => {
    calls.push([options.method ?? 'GET', url, options.body ? JSON.parse(options.body) : null])
    assert.equal(options.credentials, 'include')
    return new Response(JSON.stringify({ member: { member_id: 7 } }), { status: 200 })
  }
  try {
    await codeShuffleApi.config()
    await codeShuffleApi.start('EASY')
    await codeShuffleApi.start('HARD', 5)
    await codeShuffleApi.current()
    await codeShuffleApi.run(3)
    await codeShuffleApi.submit(3, { requestId: 'u-1', order: ['a', 'b'] })
    await codeShuffleApi.abandon(3)
    await codeShuffleApi.result(3)
    await codeShuffleApi.records({ difficulty: 'EASY', mode: 'RANKED', limit: 20, offset: 20 })
    await codeShuffleApi.rankings('HARD')
    assert.equal(await fetchMemberId(), 7)
  } finally {
    globalThis.fetch = original
  }
  const base = '/api/gamezone/python-block'
  assert.deepEqual(calls, [
    ['GET', `${base}/config`, null],
    ['POST', `${base}/runs`, { difficulty: 'EASY' }],
    ['POST', `${base}/runs`, { difficulty: 'HARD', retry_of: 5 }],
    ['GET', `${base}/runs/current`, null],
    ['GET', `${base}/runs/3`, null],
    ['POST', `${base}/runs/3/submissions`, { request_id: 'u-1', order: ['a', 'b'] }],
    ['POST', `${base}/runs/3/abandon`, null],
    ['GET', `${base}/runs/3/result`, null],
    ['GET', `${base}/me/records?difficulty=EASY&mode=RANKED&limit=20&offset=20`, null],
    ['GET', `${base}/rankings?difficulty=HARD`, null],
    ['GET', '/auth/me', null],
  ])
})

test('API 모듈: 응답이 오지 않으면 제한 시간 뒤 처리 여부를 모르는 실패로 바꾼다', async (t) => {
  const { codeShuffleApi, REQUEST_TIMEOUT_MS } = await load(`${DIR}/codeShuffleApi.js`)
  const { describeError } = await load(`${DIR}/errors.js`)
  const original = globalThis.fetch
  globalThis.fetch = (_, { signal }) => new Promise((_resolve, reject) => {
    signal.addEventListener('abort', () => reject(new DOMException('aborted', 'AbortError')))
  })
  t.mock.timers.enable({ apis: ['setTimeout'] })
  try {
    const lost = codeShuffleApi.run(1).catch((error) => error)
    t.mock.timers.tick(REQUEST_TIMEOUT_MS)
    assert.equal(describeError(await lost).uncertain, true)

    const controller = new AbortController()
    const cancelled = codeShuffleApi.run(1, controller.signal).catch((error) => error)
    controller.abort()
    assert.equal(describeError(await cancelled), null)
  } finally {
    globalThis.fetch = original
  }
})
