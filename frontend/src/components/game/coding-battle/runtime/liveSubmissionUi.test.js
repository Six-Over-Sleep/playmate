import test from 'node:test'
import assert from 'node:assert/strict'

import {
  getRemainingAttempts,
  getLivePlayerStatus,
  canSubmitLive,
  getLiveSubmitLabel,
  isDefiniteRejection,
} from './liveSubmissionUi.js'

const player = {
  remaining_attempts: 3,
  used_attempts: 0,
  can_submit: true,
  submission_pending: false,
  submission_status: null,
}

test('server determines remaining hearts', () => {
  assert.equal(getRemainingAttempts(player), 3)

  assert.equal(
    getRemainingAttempts({
      ...player,
      remaining_attempts: 1,
    }),
    1,
  )
})

test('invalid attempt count fails closed', () => {
  for (const value of [null, '3', -1, 4, 1.5]) {
    assert.equal(
      getRemainingAttempts({
        remaining_attempts: value,
      }),
      0,
    )
  }
})

test('pending submission shows judging status', () => {
  assert.equal(
    getLivePlayerStatus({
      ...player,
      submission_pending: true,
    }),
    '채점 중',
  )
})

test('accepted submission is not displayed as victory', () => {
  assert.equal(
    getLivePlayerStatus({
      ...player,
      submission_status: 'ACCEPTED',
    }),
    '정답 제출 완료',
  )
})

test('three charged attempts are exhausted', () => {
  assert.equal(
    getLivePlayerStatus({
      ...player,
      used_attempts: 3,
      remaining_attempts: 0,
    }),
    '제출 기회 소진',
  )
})

test('new submission requires authoritative permission', () => {
  assert.equal(
    canSubmitLive({
      player,
      ready: true,
    }),
    true,
  )

  assert.equal(
    canSubmitLive({
      player: {
        ...player,
        can_submit: false,
      },
      ready: true,
    }),
    false,
  )
})

test('missing snapshot does not allow submission', () => {
  assert.equal(
    canSubmitLive({
      player: null,
      ready: true,
    }),
    false,
  )
})

test('expired match blocks new submission', () => {
  assert.equal(
    canSubmitLive({
      player,
      ready: true,
      expired: true,
    }),
    false,
  )
})

test('existing request can be recovered after deadline', () => {
  assert.equal(
    canSubmitLive({
      player,
      expired: true,
      retry: true,
    }),
    true,
  )
})

test('busy request cannot be retried concurrently', () => {
  assert.equal(
    canSubmitLive({
      player,
      retry: true,
      busy: true,
    }),
    false,
  )
})

test('accepted state blocks additional submission', () => {
  assert.equal(
    canSubmitLive({
      player,
      ready: true,
      accepted: true,
    }),
    false,
  )
})

test('pending server submission blocks new request', () => {
  assert.equal(
    canSubmitLive({
      player: {
        ...player,
        submission_pending: true,
      },
      ready: true,
    }),
    false,
  )
})

test('retry button checks existing result', () => {
  assert.equal(
    getLiveSubmitLabel({
      player,
      retry: true,
      expired: true,
    }),
    '제출 결과 다시 확인',
  )
})

test('confirmed server rejection clears unsent job', () => {
  assert.equal(
    isDefiniteRejection({
      status: 429,
      data: {
        detail: 'SUBMISSION_TOO_FREQUENT',
      },
    }, {
      submissionId: null,
    }),
    true,
  )
})

test('uncertain network failure preserves request ID', () => {
  assert.equal(
    isDefiniteRejection(
      new Error('Network error'),
      { submissionId: null },
    ),
    false,
  )
})

test('known submission keeps recovery data', () => {
  assert.equal(
    isDefiniteRejection({
      status: 409,
      data: {
        detail: 'DEADLINE_EXCEEDED',
      },
    }, {
      submissionId: '100',
    }),
    false,
  )
})
