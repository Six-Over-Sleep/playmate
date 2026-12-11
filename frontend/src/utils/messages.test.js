// node --test src/utils/messages.test.js
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { test } from 'node:test'

import {
  appendPage,
  buildChatTimeline,
  canMessageAuthor,
  conversationSourceLabel,
  conversationTitle,
  createClientMessageId,
  createPoller,
  createThrottledLoader,
  formatConversationTime,
  isNearBottom,
  mergeMessages,
  messageErrorText,
  nextPollDelay,
  notifyUnreadCount,
  onUnreadCount,
  parseMessagesPath,
  previewText,
  shouldSubmitOnEnter,
  unreadBadgeLabel,
  updateConversation,
  validateMessageBody,
} from './messages.js'

const policy = JSON.parse(readFileSync(new URL('../../../shared/messagePolicy.json', import.meta.url), 'utf8'))
const MAX = policy.bodyMaxLength

test('공백·빈 쪽지는 보낼 수 없고 최대 글자 수는 서버와 같다', () => {
  assert.equal(MAX, 1000)
  assert.match(validateMessageBody('', MAX), /입력/)
  assert.match(validateMessageBody('   \n\t ', MAX), /입력/)
  assert.equal(validateMessageBody('안녕하세요', MAX), '')
  assert.equal(validateMessageBody(`  ${'가'.repeat(MAX)}  `, MAX), '')
  assert.match(validateMessageBody('가'.repeat(MAX + 1), MAX), /1,000자/)
})

test('클라이언트 쪽지 키는 UUID v4 형식이며 randomUUID가 없어도 만들어진다', () => {
  const uuid = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/
  assert.match(createClientMessageId(), uuid)
  const fallback = createClientMessageId({ getRandomValues: (bytes) => bytes.fill(255) })
  assert.match(fallback, uuid)
  assert.notEqual(createClientMessageId(), createClientMessageId())
})

test('Badge는 0이면 숨기고 99를 넘거나 서버 상한이면 99+', () => {
  assert.equal(unreadBadgeLabel(0), '')
  assert.equal(unreadBadgeLabel(undefined), '')
  assert.equal(unreadBadgeLabel(3), '3')
  assert.equal(unreadBadgeLabel(99), '99')
  assert.equal(unreadBadgeLabel(100), '99+')
  assert.equal(unreadBadgeLabel(42, true), '99+')
})

test('작성자 메뉴는 본인·삭제·탈퇴 작성자에게 표시하지 않는다', () => {
  assert.equal(canMessageAuthor({ is_owner: false, author_name: '익명' }), true)
  assert.equal(canMessageAuthor({ is_owner: false, author_name: '민혁' }), true)
  assert.equal(canMessageAuthor({ is_owner: true, author_name: '민혁' }), false)
  assert.equal(canMessageAuthor({ is_owner: false, is_deleted: true, author_name: '' }), false)
  assert.equal(canMessageAuthor({ is_owner: false, author_name: '탈퇴한 사용자' }), false)
  assert.equal(canMessageAuthor(null), false)
})

test('오류 문구: 401·503은 고정 안내, 그 외에는 서버 문구', () => {
  assert.match(messageErrorText({ status: 401, message: 'x' }), /로그인/)
  assert.match(messageErrorText({ status: 503, message: 'host=db' }), /일시적인/)
  assert.equal(messageErrorText({ status: 429, message: '쪽지는 1시간에 최대 10개까지' }), '쪽지는 1시간에 최대 10개까지')
  assert.match(messageErrorText(new Error('')), /보내지 못했습니다/)
})

test('다음 페이지를 이어 붙일 때 같은 쪽지는 한 번만 표시한다', () => {
  const merged = appendPage([{ id: 3 }, { id: 2 }], { items: [{ id: 2 }, { id: 1 }] })
  assert.deepEqual(merged.map((item) => item.id), [3, 2, 1])
  assert.deepEqual(appendPage([{ id: 1 }], null), [{ id: 1 }])
})

test('읽음 처리 결과 개수를 헤더 구독자에게 전달하고 구독 해제 후에는 받지 않는다', () => {
  const target = new EventTarget()
  const seen = []
  const off = onUnreadCount((count, capped) => seen.push([count, capped]), target)
  notifyUnreadCount(4, target)
  notifyUnreadCount(100, target, true)
  off()
  notifyUnreadCount(1, target)
  assert.deepEqual(seen, [[4, false], [100, true]])
})

test('조회 제한: 진행 중 요청은 공유, 최소 간격 안의 재조회는 생략, force는 즉시 조회', async () => {
  let clock = 0
  let calls = 0
  let release
  const load = () => {
    calls += 1
    return new Promise((resolve) => { release = resolve })
  }
  const run = createThrottledLoader(load, 60_000, () => clock)

  const first = run()
  assert.equal(run(), first, '진행 중이면 같은 Promise')
  await Promise.resolve()
  release('a')
  await first
  assert.equal(calls, 1)

  clock = 30_000
  assert.equal(run(), null, '간격 안에서는 요청하지 않음')
  assert.equal(calls, 1)

  const forced = run({ force: true })
  await Promise.resolve()
  release('b')
  await forced
  assert.equal(calls, 2)

  clock = 200_000
  const later = run()
  await Promise.resolve()
  release('c')
  await later
  assert.equal(calls, 3)
})

// ---------------------------------------------------------------- 대화방(채팅형)

test('경로: 목록·대화방·차단 관리. 잘못된 ID는 목록으로', () => {
  assert.deepEqual(parseMessagesPath('/messages'), { view: 'list', conversationId: null })
  assert.deepEqual(parseMessagesPath('/messages/'), { view: 'list', conversationId: null })
  assert.deepEqual(parseMessagesPath('/messages/42'), { view: 'room', conversationId: 42 })
  assert.deepEqual(parseMessagesPath('/messages/blocks'), { view: 'blocks', conversationId: null })
  assert.deepEqual(parseMessagesPath('/messages/0'), { view: 'list', conversationId: null })
  assert.deepEqual(parseMessagesPath('/messages/abc'), { view: 'list', conversationId: null })
  assert.deepEqual(parseMessagesPath('/messages/sent'), { view: 'list', conversationId: null })
  assert.deepEqual(parseMessagesPath('/messages/99999999999999999999'), { view: 'list', conversationId: null })
})

test('새 메시지 합치기: 중복 제거·오래된 순, 새 것이 없으면 같은 배열(재렌더링 방지)', () => {
  const current = [{ id: 1 }, { id: 3 }]
  assert.equal(mergeMessages(current, []), current)
  assert.equal(mergeMessages(current, [{ id: 3 }]), current)
  assert.deepEqual(mergeMessages(current, [{ id: 5 }, { id: 2 }, { id: 3 }]).map((m) => m.id), [1, 2, 3, 5])
})

test('말풍선 배치: 날짜 구분선, 같은 사람·같은 분 묶음, 받은 묶음 첫 줄만 프로필, 묶음 끝에만 시각', () => {
  const at = (day, hour, minute, second = 0) => new Date(2026, 11, day, hour, minute, second).toISOString()
  const messages = [
    { id: 1, is_mine: false, created_at: at(7, 23, 59, 10) },
    { id: 2, is_mine: false, created_at: at(8, 9, 0, 1) },
    { id: 3, is_mine: false, created_at: at(8, 9, 0, 40) },
    { id: 4, is_mine: true, created_at: at(8, 9, 0, 50) },
    { id: 5, is_mine: true, created_at: at(8, 9, 1, 5) },
  ]
  const rows = buildChatTimeline(messages)
  assert.deepEqual(rows.map((row) => row.type), ['date', 'message', 'date', 'message', 'message', 'message', 'message'])
  assert.match(rows[0].label, /2026년 12월 7일/)
  assert.match(rows[2].label, /12월 8일/)
  const byId = Object.fromEntries(rows.filter((r) => r.type === 'message').map((r) => [r.message.id, r]))
  assert.deepEqual([byId[2].showProfile, byId[2].showTime], [true, false])     // 묶음 시작: 프로필, 시각 없음
  assert.deepEqual([byId[3].showProfile, byId[3].showTime], [false, true])     // 같은 분 이어짐: 시각만
  assert.deepEqual([byId[4].showProfile, byId[4].showTime], [false, true])     // 내 메시지는 프로필 없음
  assert.equal(byId[5].groupStart, true)                                         // 분이 바뀌면 새 묶음
  assert.deepEqual(buildChatTimeline([]), [])
})

test('목록 시각: 오늘은 시각, 어제, 올해는 월·일, 그 전은 연도 포함', () => {
  const now = new Date(2026, 11, 8, 15, 0)
  assert.match(formatConversationTime(new Date(2026, 11, 8, 9, 5).toISOString(), now), /9:05/)
  assert.equal(formatConversationTime(new Date(2026, 11, 7, 23, 0).toISOString(), now), '어제')
  assert.equal(formatConversationTime(new Date(2026, 0, 3).toISOString(), now), '1월 3일')
  assert.equal(formatConversationTime(new Date(2025, 11, 31).toISOString(), now), '2025. 12. 31.')
  assert.equal(formatConversationTime('bad', now), '')
})

test('원문이 삭제·비공개면 안전한 대체 제목', () => {
  assert.equal(conversationTitle({ source_title: '스터디 모집' }), '스터디 모집')
  assert.equal(conversationTitle({ source_title: null }), '삭제되었거나 볼 수 없는 글')
  assert.equal(conversationSourceLabel({ source_type: 'COMMENT' }), '댓글에서 시작한 대화')
  assert.equal(conversationSourceLabel({ source_type: 'POST' }), '게시글에서 시작한 대화')
  assert.equal(previewText('  첫 줄\n\n둘째   줄 ', 6), '첫 줄 둘째')
})

test('목록 갱신: 새 메시지는 맨 위로, 읽음은 자리 유지, 없는 대화방은 그대로', () => {
  const items = [{ id: 1, unread_count: 0 }, { id: 2, unread_count: 3 }, { id: 3, unread_count: 0 }]
  assert.deepEqual(updateConversation(items, 3, { preview: 'x' }, { moveToTop: true }).map((i) => i.id), [3, 1, 2])
  const read = updateConversation(items, 2, { unread_count: 0 })
  assert.deepEqual(read.map((i) => [i.id, i.unread_count]), [[1, 0], [2, 0], [3, 0]])
  assert.equal(updateConversation(items, 9, { preview: 'x' }), items)
  assert.equal(items[1].unread_count, 3, '원본은 바꾸지 않는다')
})

test('스크롤: 아래쪽 끝 근처에서만 자동으로 내린다', () => {
  assert.equal(isNearBottom({ scrollTop: 880, scrollHeight: 1500, clientHeight: 500 }), true)
  assert.equal(isNearBottom({ scrollTop: 200, scrollHeight: 1500, clientHeight: 500 }), false)
})

test('Enter 전송·Shift+Enter 줄바꿈·한글 조합 중 Enter 무시', () => {
  assert.equal(shouldSubmitOnEnter({ key: 'Enter' }), true)
  assert.equal(shouldSubmitOnEnter({ key: 'Enter', shiftKey: true }), false)
  assert.equal(shouldSubmitOnEnter({ key: 'Enter', nativeEvent: { isComposing: true } }), false)
  assert.equal(shouldSubmitOnEnter({ key: 'Enter', isComposing: true }), false)
  assert.equal(shouldSubmitOnEnter({ key: 'Enter', keyCode: 229 }), false)
  assert.equal(shouldSubmitOnEnter({ key: 'a' }), false)
})

test('polling 간격: 실패할수록 두 배, 최대값 제한', () => {
  assert.equal(nextPollDelay(12_000, 0, 60_000), 12_000)
  assert.equal(nextPollDelay(12_000, 1, 60_000), 24_000)
  assert.equal(nextPollDelay(12_000, 2, 60_000), 48_000)
  assert.equal(nextPollDelay(12_000, 5, 60_000), 60_000)
})

function fakeTimers() {
  let seq = 0
  const queue = new Map()
  return {
    setTimeout(fn, delay) { seq += 1; queue.set(seq, { fn, delay }); return seq },
    clearTimeout(id) { queue.delete(id) },
    pending() { return [...queue.values()].map((t) => t.delay) },
    async fire() {
      const [id, timer] = [...queue.entries()][0]
      queue.delete(id)
      await timer.fn()
    },
  }
}

test('poller: 한 개의 예약, 숨김이면 멈춤, 복귀하면 즉시 확인, 실패 시 간격 증가, stop 후 예약 없음', async () => {
  const timers = fakeTimers()
  let visible = true
  let clock = 0
  let calls = 0
  let fail = false
  const poller = createPoller({
    run: async () => {
      calls += 1
      if (fail) throw new Error('network')
    },
    intervalMs: 12_000,
    maxIntervalMs: 60_000,
    isVisible: () => visible,
    timers,
    now: () => clock,
  })
  poller.start()
  assert.deepEqual(timers.pending(), [12_000])
  await timers.fire()
  assert.equal(calls, 1)
  assert.deepEqual(timers.pending(), [12_000])

  fail = true
  await timers.fire()
  assert.deepEqual(timers.pending(), [24_000], '실패하면 간격 두 배')
  fail = false

  visible = false
  await timers.fire()
  assert.equal(calls, 2, '숨김 상태에서는 요청하지 않음')
  assert.deepEqual(timers.pending(), [], '숨김 상태에서는 예약도 하지 않음')

  visible = true
  clock = 100_000
  poller.wake()
  assert.deepEqual(timers.pending(), [0], '돌아오면 즉시 확인')
  await timers.fire()
  assert.equal(calls, 3)
  assert.deepEqual(timers.pending(), [12_000], '성공하면 기본 간격')

  poller.wake()
  assert.deepEqual(timers.pending(), [12_000], '방금 확인했다면 다음 예약 유지')

  poller.stop()
  assert.deepEqual(timers.pending(), [])
  poller.wake()
  assert.deepEqual(timers.pending(), [], 'stop 이후에는 다시 예약하지 않음')
})
