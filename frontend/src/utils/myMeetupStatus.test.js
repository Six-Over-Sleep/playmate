import test from 'node:test'
import assert from 'node:assert/strict'
import { HOST_WITHDRAWN_LABEL, getMyMeetupView } from './myMeetupStatus.js'

test('모임장 탈퇴로 종료된 모임은 전용 문구를 보이고 상세로 이동하지 않는다', () => {
  const view = getMyMeetupView({ state: 'CLOSED', host_withdrawn: true })
  assert.deepEqual(view, { label: '모임장 탈퇴로 모집 종료', isOpen: false, linkable: false })
  assert.equal(HOST_WITHDRAWN_LABEL, '모임장 탈퇴로 모집 종료')
  assert.doesNotMatch(HOST_WITHDRAWN_LABEL, /Discord|채널/)
})

test('일반 모임의 기존 상태 표시와 상세 이동은 그대로다', () => {
  assert.deepEqual(getMyMeetupView({ state: 'OPEN', host_withdrawn: false }),
    { label: '모집 중', isOpen: true, linkable: true })
  assert.deepEqual(getMyMeetupView({ state: 'CLOSED' }),
    { label: '모집 마감', isOpen: false, linkable: true })
  assert.deepEqual(getMyMeetupView({ state: 'close' }),
    { label: '모집 마감', isOpen: false, linkable: true })
  assert.deepEqual(getMyMeetupView({}), { label: '상태 미정', isOpen: false, linkable: true })
})

test('구버전 응답(필드 없음)이나 참이 아닌 값은 탈퇴 종료로 보지 않는다', () => {
  for (const value of [undefined, null, false, 'true', 1]) {
    assert.equal(getMyMeetupView({ state: 'OPEN', host_withdrawn: value }).linkable, true)
  }
})
