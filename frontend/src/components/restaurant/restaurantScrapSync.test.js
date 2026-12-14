import test from 'node:test'
import assert from 'node:assert/strict'
import { createScrapSync, scrapChannelName, scrapSavedFor, SCRAP_MESSAGE_TYPE } from './restaurantScrapSync.js'

// 브라우저 BroadcastChannel처럼 같은 이름의 "다른" 인스턴스에만 비동기로 전달하는 가짜 채널
function createChannelHub() {
  const channels = new Set()
  const sent = []
  class FakeChannel {
    constructor(name) {
      this.name = name
      this.onmessage = null
      this.closed = false
      channels.add(this)
    }
    postMessage(data) {
      if (this.closed) throw new Error('InvalidStateError')
      sent.push({ name: this.name, data })
      for (const other of channels) {
        if (other !== this && other.name === this.name && !other.closed) {
          setTimeout(() => other.onmessage?.({ data: structuredClone(data) }), 0)
        }
      }
    }
    close() {
      this.closed = true
      channels.delete(this)
    }
  }
  return { FakeChannel, sent, channels, inject(name, data) {
    for (const channel of channels) if (channel.name === name) channel.onmessage?.({ data })
  } }
}

function deferred() {
  let resolve
  let reject
  const promise = new Promise((ok, fail) => { resolve = ok; reject = fail })
  return { promise, resolve, reject }
}

// 서버 스크랩 상태와, 요청이 서버에 "도착"하는 순서를 테스트가 직접 정하는 가짜 API
function createServer() {
  const saved = new Map()
  const calls = []
  return {
    saved,
    calls,
    apiFor() {
      return {
        setScrap(id, value) {
          const call = { id, value, ...deferred() }
          calls.push(call)
          return call.promise
        },
      }
    },
    // 서버에 반영한 뒤 응답을 돌려줍니다(PUT/DELETE는 멱등).
    apply(call) {
      saved.set(call.id, call.value)
      call.resolve({ restaurant_id: call.id, scrapped_by_me: call.value })
    },
    // 서버 반영은 되었지만 응답은 나중에 돌려주는 경우
    applyOnly(call) {
      saved.set(call.id, call.value)
    },
    respond(call) {
      call.resolve({ restaurant_id: call.id, scrapped_by_me: call.value })
    },
  }
}

const tick = () => new Promise((resolve) => setTimeout(resolve, 5))

function openTab({ memberId = 7, server, hub, onUnauthorized } = {}) {
  const sync = createScrapSync({ memberId, api: server.apiFor(), onUnauthorized, Channel: hub ? hub.FakeChannel : null })
  const disconnect = sync.connect()
  // 화면 조회를 흉내 냅니다. 조회 시작 시각을 받고 서버 값을 읽습니다.
  function read(id) {
    const fetchedAt = sync.beginRead()
    return { fetchedAt, serverSaved: server.saved.get(id) === true }
  }
  function display(id, snapshot) {
    return scrapSavedFor(sync.getSnapshot(), id, snapshot.serverSaved, snapshot.fetchedAt)
  }
  return { sync, disconnect, read, display }
}

test('스크랩: 같은 탭에서 등록·취소하고, 요청 중 중복 클릭은 보내지 않는다', async () => {
  const server = createServer()
  const hub = createChannelHub()
  const tab = openTab({ server, hub })
  const view = tab.read(1)
  assert.equal(tab.display(1, view), false)

  const first = tab.sync.setScrap(1, true)
  assert.equal(tab.sync.getSnapshot().pending[1], true)
  assert.equal(await tab.sync.setScrap(1, true), null, '진행 중에는 두 번째 요청을 보내지 않음')
  assert.equal(server.calls.length, 1)
  server.apply(server.calls[0])
  await first
  assert.equal(tab.sync.getSnapshot().pending[1], undefined)
  assert.equal(tab.display(1, view), true, '조회 전에 끝난 내 변경이 화면에 반영됨')

  const second = tab.sync.setScrap(1, false)
  server.apply(server.calls[1])
  await second
  assert.equal(tab.display(1, view), false)
  assert.equal(hub.sent.length, 2, '확정된 변경마다 알림 1건')
  assert.deepEqual(hub.sent[0].data, { type: SCRAP_MESSAGE_TYPE, memberId: '7', restaurantId: 1 })
})

test('스크랩: 다른 탭의 순차 변경은 값이 아니라 재조회 신호로 반영된다', async () => {
  const server = createServer()
  const hub = createChannelHub()
  const a = openTab({ server, hub })
  const b = openTab({ server, hub })
  const bView = b.read(1)

  const save = a.sync.setScrap(1, true)
  server.apply(server.calls[0])
  await save
  await tick()
  assert.equal(b.sync.getSnapshot().revision, 1, 'B탭은 다시 조회하라는 신호만 받음')
  assert.equal(b.display(1, bView), false, 'B탭은 이전 조회 결과를 임의로 바꾸지 않음')
  const refreshed = b.read(1)
  assert.equal(b.display(1, refreshed), true, '재조회한 서버 값이 기준')

  const cancel = b.sync.setScrap(1, false)
  server.apply(server.calls[1])
  await cancel
  await tick()
  assert.equal(a.sync.getSnapshot().revision, 1)
  assert.equal(a.display(1, a.read(1)), false)
  assert.equal(hub.sent.length, 2, '알림을 받은 탭은 다시 보내지 않아 무한 전파가 없음')
})

test('스크랩: A탭 취소 응답이 늦는 동안 B탭이 등록하면, A 응답 후 서버를 다시 조회해 최종 상태를 맞춘다', async () => {
  const server = createServer()
  server.saved.set(1, true)
  const hub = createChannelHub()
  const a = openTab({ server, hub })
  const b = openTab({ server, hub })

  const cancel = a.sync.setScrap(1, false) // A: DELETE (서버에는 먼저 반영, 응답은 지연)
  server.applyOnly(server.calls[0])
  const save = b.sync.setScrap(1, true) // B: PUT (나중에 반영, 서버 최종값 true)
  server.apply(server.calls[1])
  await save
  await tick()
  assert.equal(a.sync.getSnapshot().revision, 0, '요청 중 받은 신호는 보류(유실 아님)')

  server.respond(server.calls[0])
  await cancel
  assert.equal(a.sync.getSnapshot().revision, 1, 'A 요청이 끝난 뒤 한 번 재조회')
  assert.equal(a.display(1, a.read(1)), true, '늦게 도착한 A의 취소 응답이 서버 최신값을 덮지 않음')
})

test('스크랩: 반대 순서 경합(B 알림이 A 응답 뒤 도착)에서도 서버 값으로 수렴한다', async () => {
  const server = createServer()
  const hub = createChannelHub()
  const a = openTab({ server, hub })
  const b = openTab({ server, hub })

  const save = a.sync.setScrap(1, true)
  const cancel = b.sync.setScrap(1, false)
  server.applyOnly(server.calls[0]) // A PUT 먼저 반영
  server.applyOnly(server.calls[1]) // B DELETE 나중 반영 → 서버 최종 false
  server.respond(server.calls[0])
  await save
  assert.equal(a.display(1, { fetchedAt: 0, serverSaved: false }), true, 'A는 자기 응답을 먼저 표시')
  server.respond(server.calls[1])
  await cancel
  await tick()
  assert.equal(a.sync.getSnapshot().revision, 1, 'B 알림으로 A가 재조회')
  assert.equal(a.display(1, a.read(1)), false, '재조회 결과(서버 최종값)가 A의 이전 응답보다 우선')
  assert.equal(b.display(1, b.read(1)), false)
})

test('스크랩: 요청 전에 시작된 오래된 조회 응답은 이후 확정된 변경을 덮지 않는다', async () => {
  const server = createServer()
  const tab = openTab({ server })
  const staleRead = tab.read(1) // 변경 전에 시작된 조회(서버 값 false)
  const save = tab.sync.setScrap(1, true)
  server.apply(server.calls[0])
  await save
  assert.equal(tab.display(1, staleRead), true, '늦게 도착한 오래된 조회는 무시')
  server.saved.set(1, false) // 이후 다른 곳에서 취소됨
  assert.equal(tab.display(1, tab.read(1)), false, '변경 이후에 시작된 조회는 서버 값을 그대로 표시')
})

test('스크랩: 다른 회원·잘못된 형식의 메시지는 무시하고, 채널 이름도 회원별로 나뉜다', async () => {
  const server = createServer()
  const hub = createChannelHub()
  const tab = openTab({ memberId: 7, server, hub })
  assert.equal(scrapChannelName(7), 'playmate-restaurant-scraps:7')
  assert.notEqual(scrapChannelName(7), scrapChannelName(8))
  assert.equal(scrapChannelName(null), null)

  const other = openTab({ memberId: 8, server, hub })
  const save = other.sync.setScrap(1, true)
  server.apply(server.calls[0])
  await save
  await tick()
  assert.equal(tab.sync.getSnapshot().revision, 0, '다른 회원 채널의 알림은 받지 않음')

  const name = scrapChannelName(7)
  for (const data of [
    null, 'x', { type: 'other', memberId: '7', restaurantId: 1 },
    { type: SCRAP_MESSAGE_TYPE, memberId: '8', restaurantId: 1 },
    { type: SCRAP_MESSAGE_TYPE, memberId: '7', restaurantId: '1' },
    { type: SCRAP_MESSAGE_TYPE, memberId: '7', restaurantId: -1 },
    { type: SCRAP_MESSAGE_TYPE, memberId: '7', restaurantId: 1.5 },
  ]) hub.inject(name, data)
  assert.equal(tab.sync.getSnapshot().revision, 0, '같은 채널이라도 형식이 틀리거나 회원이 다르면 무시')
  hub.inject(name, { type: SCRAP_MESSAGE_TYPE, memberId: '7', restaurantId: 1 })
  assert.equal(tab.sync.getSnapshot().revision, 1)
  assert.ok(hub.sent.every(({ data }) => Object.keys(data).sort().join() === 'memberId,restaurantId,type'), '토큰·세션 값 없이 세 필드만 전송')
})

test('스크랩: 회원 전환(연결 해제) 뒤 도착한 이전 회원의 응답은 상태를 바꾸지 않고 알림도 보내지 않는다', async () => {
  const server = createServer()
  const hub = createChannelHub()
  const old = openTab({ memberId: 7, server, hub })
  const save = old.sync.setScrap(1, true)
  old.disconnect() // 로그아웃·회원 전환·언마운트
  const next = openTab({ memberId: 8, server, hub })
  server.apply(server.calls[0])
  assert.equal(await save, null)
  assert.deepEqual(old.sync.getSnapshot().overrides, {})
  assert.equal(hub.sent.length, 0)
  assert.equal(hub.channels.size, 1, '이전 회원 채널은 닫힘')
  assert.equal(next.sync.getSnapshot().revision, 0)
  assert.equal(await old.sync.setScrap(2, true), null, '해제된 세션으로는 새 요청을 보내지 않음')
})

test('스크랩: StrictMode처럼 연결·해제·재연결해도 채널은 하나만 열린다', () => {
  const server = createServer()
  const hub = createChannelHub()
  const sync = createScrapSync({ memberId: 7, api: server.apiFor(), Channel: hub.FakeChannel })
  sync.connect()()
  const disconnect = sync.connect()
  assert.equal(hub.channels.size, 1)
  disconnect()
  assert.equal(hub.channels.size, 0)
})

test('스크랩: BroadcastChannel이 없거나 생성에 실패해도 기본 스크랩은 동작한다', async () => {
  for (const Channel of [null, class { constructor() { throw new Error('unsupported') } }]) {
    const server = createServer()
    const sync = createScrapSync({ memberId: 7, api: server.apiFor(), Channel })
    sync.connect()
    const save = sync.setScrap(1, true)
    server.apply(server.calls[0])
    assert.equal((await save).scrapped_by_me, true)
    assert.equal(scrapSavedFor(sync.getSnapshot(), 1, false, 0), true)
  }
})

test('스크랩: 네트워크 실패 후 상태가 요청 전으로 돌아가 다시 시도할 수 있고, 401은 재인증 처리한다', async () => {
  const server = createServer()
  let unauthorized = 0
  const tab = openTab({ server, onUnauthorized: () => { unauthorized += 1 } })
  const failing = tab.sync.setScrap(1, true)
  server.calls[0].reject(Object.assign(new Error('네트워크 오류'), { status: 0 }))
  await assert.rejects(failing, /네트워크 오류/)
  assert.deepEqual(tab.sync.getSnapshot().pending, {})
  assert.deepEqual(tab.sync.getSnapshot().overrides, {})
  assert.equal(tab.sync.getSnapshot().revision, 0, '실패만으로는 목록을 다시 불러 화면을 비우지 않음')

  const retry = tab.sync.setScrap(1, true)
  server.apply(server.calls[1])
  assert.equal((await retry).scrapped_by_me, true, '같은 요청을 다시 보낼 수 있음')

  const expired = tab.sync.setScrap(1, false)
  server.calls[2].reject(Object.assign(new Error('로그인 필요'), { status: 401 }))
  await assert.rejects(expired)
  assert.equal(unauthorized, 1)
})

test('스크랩: 실패한 요청 중에 받은 다른 탭 신호는 실패 후 재조회로 반영된다', async () => {
  const server = createServer()
  const hub = createChannelHub()
  const tab = openTab({ server, hub })
  const failing = tab.sync.setScrap(1, true)
  hub.inject(scrapChannelName(7), { type: SCRAP_MESSAGE_TYPE, memberId: '7', restaurantId: 1 })
  server.calls[0].reject(new Error('네트워크 오류'))
  await assert.rejects(failing)
  assert.equal(tab.sync.getSnapshot().revision, 1)
})

test('마이페이지: 빈 목록에서 다른 탭 등록 신호를 받으면 재조회 결과에 새 가게가 보인다', async () => {
  const server = createServer()
  const hub = createChannelHub()
  const mypage = openTab({ server, hub })
  const other = openTab({ server, hub })

  // 이 탭에서 취소했던 가게를 다른 탭에서 다시 스크랩한 경우: 예전 로컬 결과가 서버 항목을 숨기면 안 됨
  server.saved.set(1, true)
  const cancel = mypage.sync.setScrap(1, false)
  server.apply(server.calls[0])
  await cancel
  const emptyList = mypage.read(1)
  assert.equal(scrapSavedFor(mypage.sync.getSnapshot(), 1, true, 0), false, '취소 직후 재조회 전 목록에서는 숨김')

  const save = other.sync.setScrap(1, true)
  server.apply(server.calls[1])
  await save
  await tick()
  assert.equal(mypage.sync.getSnapshot().revision, 1, '마이페이지 목록 재조회 신호')
  const refreshed = mypage.read(1)
  assert.ok(refreshed.fetchedAt > emptyList.fetchedAt)
  assert.equal(scrapSavedFor(mypage.sync.getSnapshot(), 1, true, refreshed.fetchedAt), true, '재조회한 서버 항목은 숨기지 않음')
})
