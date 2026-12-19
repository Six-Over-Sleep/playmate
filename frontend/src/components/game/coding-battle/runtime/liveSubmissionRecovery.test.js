import test from 'node:test'
import assert from 'node:assert/strict'

import {
  createSubmissionJob,
  advanceLiveSubmission,
} from './liveSubmission.js'

import {
  submissionKey,
  loadSavedSubmission,
  saveSubmissionJob,
  removeSavedSubmission,
  restoreSubmissionJob,
} from './liveSubmissionRecovery.js'

const REQUEST_ID = '550e8400-e29b-41d4-a716-446655440000'

function storage() {
  const values = new Map()

  return {
    getItem: key => values.get(key) ?? null,
    setItem: (key, value) => values.set(key, value),
    removeItem: key => values.delete(key),
  }
}

function job() {
  return createSubmissionJob({
    matchId: '500',
    requestId: REQUEST_ID,
    code: 'print(123)',
  })
}

function snapshot(changes = {}) {
  return {
    match_id: '500',
    submission_id: '100',
    request_id: REQUEST_ID,
    source_code: 'print(123)',
    remaining_attempts: 2,
    pending: true,
    judge_status: 'QUEUED',
    cases: Array.from({ length: 7 }, (_, index) => ({
      case_index: index,
      input: String(index),
    })),
    ...changes,
  }
}

test('lost response preserves original request UUID', () => {
  const cache = storage()
  const original = job()

  assert.equal(saveSubmissionJob('1', original, cache), true)

  const restored = loadSavedSubmission('1', '500', cache)

  assert.equal(restored.requestId, REQUEST_ID)
  assert.equal(restored.submissionId, null)
  assert.equal(restored.code, original.code)
})

test('accepted submission ID survives reload', () => {
  const cache = storage()
  const original = job()

  original.submissionId = '100'

  saveSubmissionJob('1', original, cache)

  const restored = loadSavedSubmission('1', '500', cache)

  assert.equal(restored.submissionId, '100')
  assert.equal(restored.running, false)
})

test('submission storage isolates members and matches', () => {
  const cache = storage()

  saveSubmissionJob('1', job(), cache)

  assert.equal(loadSavedSubmission('2', '500', cache), null)
  assert.equal(loadSavedSubmission('1', '501', cache), null)
})

test('final result clears recovery storage', () => {
  const cache = storage()

  saveSubmissionJob('1', job(), cache)
  removeSavedSubmission('1', '500', cache)

  assert.equal(loadSavedSubmission('1', '500', cache), null)
})

test('private judge results are not persisted', () => {
  const cache = storage()
  const original = job()

  original.report = {
    results: [{ stdout: 'PRIVATE OUTPUT' }],
  }

  saveSubmissionJob('1', original, cache)

  const raw = cache.getItem(submissionKey('1', '500'))

  assert.equal(raw.includes('PRIVATE OUTPUT'), false)
})

test('unavailable storage does not block submission', () => {
  assert.equal(saveSubmissionJob('1', job(), null), false)
  assert.equal(loadSavedSubmission('1', '500', null), null)
})

test('invalid recovery data is discarded', () => {
  const cache = storage()

  cache.setItem(
    submissionKey('1', '500'),
    '{"version":999}',
  )

  assert.equal(loadSavedSubmission('1', '500', cache), null)
})

test('recovery uses original server source code', async () => {
  const restored = await restoreSubmissionJob({
    api: {
      submissionStatus: async () => snapshot(),
    },
    matchId: '500',
    submissionId: '100',
  })

  assert.equal(restored.code, 'print(123)')
  assert.equal(restored.requestId, REQUEST_ID)
  assert.equal(restored.submissionId, '100')
})

test('recovery rejects a different match response', async () => {
  await assert.rejects(restoreSubmissionJob({
    api: {
      submissionStatus: async () => snapshot({
        match_id: '501',
      }),
    },
    matchId: '500',
    submissionId: '100',
  }))
})

test('recovery does not create a new submission', async () => {
  let reports = 0

  const api = {
    submissionStatus: async () => snapshot(),

    submitCode: async () => {
      throw new Error('Duplicate submission created')
    },

    reportSubmission: async () => {
      reports++

      return snapshot({
        pending: false,
        judge_status: 'ACCEPTED',
        cases: [],
      })
    },
  }

  const restored = await restoreSubmissionJob({
    api,
    matchId: '500',
    submissionId: '100',
  })

  const result = await advanceLiveSubmission({
    api,
    job: restored,
    judge: async ({ code, cases }) => {
      assert.equal(code, 'print(123)')

      return {
        results: cases.map(item => ({
          case_index: item.case_index,
          status: 'ok',
          stdout: '123',
        })),
      }
    },
  })

  assert.equal(result.judge_status, 'ACCEPTED')
  assert.equal(reports, 1)
})

test('already finalized submission is not executed again', async () => {
  const api = {
    submissionStatus: async () => snapshot({
      pending: false,
      judge_status: 'ACCEPTED',
      cases: [],
    }),
  }

  const restored = await restoreSubmissionJob({
    api,
    matchId: '500',
    submissionId: '100',
  })

  const result = await advanceLiveSubmission({
    api,
    job: restored,
    judge: async () => {
      throw new Error('Unexpected execution')
    },
  })

  assert.equal(result.judge_status, 'ACCEPTED')
})

test('expired submission remains uncharged after recovery', async () => {
  const api = {
    submissionStatus: async () => snapshot({
      pending: false,
      judge_status: 'SYSTEM_ERROR',
      remaining_attempts: 3,
      cases: [],
    }),
  }

  const restored = await restoreSubmissionJob({
    api,
    matchId: '500',
    submissionId: '100',
  })

  const result = await advanceLiveSubmission({
    api,
    job: restored,
  })

  assert.equal(result.remaining_attempts, 3)
  assert.equal(result.judge_status, 'SYSTEM_ERROR')
})
