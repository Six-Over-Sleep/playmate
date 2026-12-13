import test from 'node:test'
import assert from 'node:assert/strict'
import { createKakaoSdkLoader, searchKakaoPlaces } from './kakaoMap.js'

// 테스트용 최소 DOM: head에 붙은 script, 이벤트 리스너, remove()만 흉내 냅니다.
function createFakeDom() {
  const head = []
  function createElement() {
    const listeners = { load: new Set(), error: new Set() }
    const script = {
      dataset: {},
      async: false,
      src: '',
      addEventListener(type, listener, options) {
        const wrapped = options?.once
          ? Object.assign((event) => { listeners[type].delete(wrapped); listener(event) }, { original: listener })
          : Object.assign((event) => listener(event), { original: listener })
        listeners[type].add(wrapped)
      },
      removeEventListener(type, listener) {
        for (const wrapped of listeners[type]) if (wrapped.original === listener) listeners[type].delete(wrapped)
      },
      dispatch(type) {
        for (const listener of [...listeners[type]]) listener({ type })
      },
      listenerCount() {
        return listeners.load.size + listeners.error.size
      },
      remove() {
        const index = head.indexOf(script)
        if (index >= 0) head.splice(index, 1)
      },
    }
    return script
  }
  const document = {
    head: { appendChild: (script) => head.push(script) },
    createElement,
    querySelector: (selector) => {
      assert.equal(selector, 'script[data-kakao-map-sdk="true"]')
      return head.find((script) => script.dataset.kakaoMapSdk === 'true') ?? null
    },
  }
  return { document, head }
}

// SDK 스크립트 실행을 흉내 냅니다. initialize가 false면 kakao.maps.load 콜백이 오지 않습니다(예: 등록되지 않은 도메인).
function installSdk(win, { initialize = true } = {}) {
  const callbacks = []
  win.kakao = {
    maps: {
      load(callback) {
        callbacks.push(callback)
        if (initialize) setTimeout(() => finish(), 0)
      },
    },
  }
  function finish() {
    win.kakao.maps.services = { Places: class {}, Status: { OK: 'OK', ZERO_RESULT: 'ZERO_RESULT' } }
    win.kakao.maps.LatLng = class {}
    callbacks.splice(0).forEach((callback) => callback())
  }
  return { finish, callbacks }
}

function setup({ timeoutMs = 50, appKey = 'test-key' } = {}) {
  const dom = createFakeDom()
  const win = { setTimeout, clearTimeout }
  const load = createKakaoSdkLoader({ getAppKey: () => appKey, getWindow: () => win, getDocument: () => dom.document, timeoutMs })
  return { ...dom, win, load }
}

const wait = (ms = 5) => new Promise((resolve) => setTimeout(resolve, ms))

test('지도 SDK: 최초 정상 로딩, 동시 요청은 script 하나와 Promise 하나를 공유한다', async () => {
  const { head, win, load } = setup()
  const first = load()
  const second = load()
  assert.equal(first, second)
  assert.equal(head.length, 1)
  assert.match(head[0].src, /autoload=false&libraries=services$/)
  installSdk(win)
  head[0].dispatch('load')
  assert.equal(await first, win.kakao)
  assert.equal(head[0].listenerCount(), 1, '성공 후 시도용 리스너는 모두 해제(남은 1개는 script 상태 기록용 error 리스너)')
})

test('지도 SDK: 이미 준비된 SDK(모임에서 먼저 로딩)는 다시 불러오지 않는다', async () => {
  const { head, win, load } = setup({ appKey: '' })
  installSdk(win).finish()
  assert.equal(await load(), win.kakao, '키 확인 없이 준비된 SDK 재사용')
  assert.equal(head.length, 0)
})

test('지도 SDK: 키가 없으면 기존 문구로 바로 실패한다', async () => {
  const { head, load } = setup({ appKey: '' })
  await assert.rejects(load(), (error) => error.code === 'NO_KEY' && error.message === 'VITE_KAKAO_MAP_KEY가 설정되지 않았어요.')
  assert.equal(head.length, 0)
})

test('지도 SDK: script error 시 리스너·script를 정리하고, 다시 호출하면 새 script로 복구한다(자동 재시도 없음)', async () => {
  const { head, win, load } = setup()
  const failed = load()
  const script = head[0]
  script.dispatch('error')
  await assert.rejects(failed, (error) => error.code === 'LOAD' && error.message === '카카오맵 SDK를 불러오지 못했어요.')
  assert.equal(head.length, 0, '실패한 script 제거')
  assert.equal(script.listenerCount(), 1, '시도용 리스너 해제(남은 1개는 문서에서 제거된 script의 상태 기록용)')
  await wait(80)
  assert.equal(head.length, 0, '스스로 다시 시도하지 않음')

  // 맛집에서 실패한 뒤 모임 화면에서 다시 호출하는 경우와 같습니다(같은 공통 로더).
  const retry = load()
  assert.equal(head.length, 1)
  assert.notEqual(head[0], script)
  installSdk(win)
  head[0].dispatch('load')
  assert.equal(await retry, win.kakao)
})

test('지도 SDK: 초기화 콜백이 오지 않으면 시간 제한으로 실패하고, 늦게 온 이전 콜백은 새 시도를 오염시키지 않는다', async () => {
  const { head, win, load } = setup({ timeoutMs: 30 })
  const first = load()
  const sdk = installSdk(win, { initialize: false })
  head[0].dispatch('load')
  await assert.rejects(first, (error) => error.code === 'TIMEOUT' && /새로고침/.test(error.message))
  assert.equal(head.length, 1, '이미 실행된 SDK script는 지우지 않음')

  const second = load()
  assert.equal(head.length, 1, '재호출 시 script를 다시 만들지 않고 초기화만 다시 시도')
  let settled = false
  second.then(() => { settled = true }, () => { settled = true })
  sdk.finish() // 첫 시도·두 번째 시도의 초기화 콜백이 모두 늦게 도착
  assert.equal(await second, win.kakao)
  assert.equal(settled, true)
  assert.equal(await load(), win.kakao, '성공 후에는 즉시 재사용')
  assert.equal(head.length, 1)
})

test('지도 SDK: 내려받는 중 시간 초과되면 script를 유지하고, 재호출은 같은 script를 기다려 중복 실행을 막는다', async () => {
  const { head, win, load } = setup({ timeoutMs: 20 })
  const first = load()
  const script = head[0]
  await assert.rejects(first, (error) => error.code === 'TIMEOUT')
  assert.equal(script.listenerCount(), 2, '상태 기록용 리스너 2개만 남고 시도용 리스너는 해제')

  const second = load()
  assert.equal(head.length, 1, '중복 script 없음')
  installSdk(win)
  script.dispatch('load') // 늦게 끝난 다운로드
  assert.equal(await second, win.kakao)
})

test('지도 SDK: 시간 초과 후 늦게 도착한 error 이벤트는 이미 끝난 시도에 영향을 주지 않는다', async () => {
  const { head, load } = setup({ timeoutMs: 20 })
  const first = load()
  const script = head[0]
  await assert.rejects(first, (error) => error.code === 'TIMEOUT')
  script.dispatch('error') // 늦은 이벤트: 시도용 리스너가 없어 아무 Promise도 바뀌지 않음
  assert.equal(script.dataset.kakaoMapSdkState, 'error')

  const next = load()
  assert.equal(head.length, 1)
  assert.notEqual(head[0], script, '이미 실패로 끝난 script는 버리고 새로 만듦')
  head[0].dispatch('error')
  await assert.rejects(next, (error) => error.code === 'LOAD')
})

test('지도 SDK: StrictMode·언마운트처럼 같은 시도를 여러 번 요청해도 시도는 하나이고, 실패 후 재시도 횟수는 호출 수만큼만 늘어난다', async () => {
  const { head, load } = setup()
  let created = 0
  for (let round = 0; round < 3; round += 1) {
    const calls = [load(), load(), load()]
    created += 1
    assert.equal(head.length, 1)
    head[0].dispatch('error')
    for (const call of calls) await assert.rejects(call)
  }
  assert.equal(created, 3)
  assert.equal(head.length, 0)
})

test('지도 SDK: searchKakaoPlaces의 기존 계약(OK→목록, ZERO_RESULT→빈 배열, 그 외→오류)을 유지한다', async () => {
  const previous = globalThis.window
  let nextStatus = 'OK'
  globalThis.window = {
    kakao: {
      maps: {
        LatLng: class {},
        services: {
          Status: { OK: 'OK', ZERO_RESULT: 'ZERO_RESULT', ERROR: 'ERROR' },
          Places: class {
            keywordSearch(keyword, callback) {
              callback(nextStatus === 'OK' ? [{ place_name: keyword }] : [], nextStatus)
            }
          },
        },
      },
    },
  }
  try {
    assert.deepEqual(await searchKakaoPlaces('카페'), [{ place_name: '카페' }])
    nextStatus = 'ZERO_RESULT'
    assert.deepEqual(await searchKakaoPlaces('없음'), [])
    nextStatus = 'ERROR'
    await assert.rejects(searchKakaoPlaces('오류'), /장소 검색 중 오류가 발생했어요/)
  } finally {
    globalThis.window = previous
  }
})
