import test from 'node:test'
import assert from 'node:assert/strict'

import {
  createSubmissionJob,
  advanceLiveSubmission,
  normalizeJudgeReport,
} from './liveSubmission.js'

const REQUEST_ID = '550e8400-e29b-41d4-a716-446655440000'

function createJob() {
  return createSubmissionJob({
    matchId: '500',
    code: 'print(1)',
    requestId: REQUEST_ID,
  })
}

function snapshot(changes = {}) {
  return {
    match_id: '500',
    submission_id: '100',
    request_id: REQUEST_ID,
    judge_status: 'QUEUED',
    pending: true,
    remaining_attempts: 2,
    cases: Array.from(
      { length: 7 },
      (_, index) => ({
        case_index: index,
        input: String(index),
      }),
    ),
    ...changes,
  }
}

function finalized(changes = {}) {
  return snapshot({
    pending: false,
    judge_status: 'ACCEPTED',
    cases: [],
    ...changes,
  })
}

function report() {
  return {
    results: Array.from(
      { length: 7 },
      (_, index) => ({
        case_index: index,
        status: 'ok',
        stdout: '1',
      }),
    ),
  }
}

function setup() {
  const calls = {
    submit: 0,
    status: 0,
    judge: 0,
    report: 0,
  }

  const api = {
    submitCode: async (matchId, requestId, code) => {
      calls.submit++

      assert.equal(matchId, '500')
      assert.equal(requestId, REQUEST_ID)
      assert.equal(code, 'print(1)')

      return snapshot()
    },

    submissionStatus: async () => {
      calls.status++
      return snapshot()
    },

    reportSubmission: async (_, id, result) => {
      calls.report++

      assert.equal(id, '100')
      assert.equal(result.results.length, 7)

      return finalized()
    },
  }

  const judge = async () => {
    calls.judge++
    return report()
  }

  return { api, judge, calls }
}

test('official submission workflow', async () => {
  const env = setup()
  const job = createJob()

  const result = await advanceLiveSubmission({
    ...env,
    job,
  })

  assert.equal(result.judge_status, 'ACCEPTED')
  assert.equal(result.remaining_attempts, 2)

  assert.deepEqual(env.calls, {
    submit: 1,
    status: 0,
    judge: 1,
    report: 1,
  })
})

test('lost submission response reuses request ID', async () => {
  const env = setup()
  const job = createJob()

  const original = env.api.submitCode
  let failed = false

  env.api.submitCode = async (...args) => {
    const result = await original(...args)

    if (!failed) {
      failed = true
      throw new Error('Network error')
    }

    return result
  }

  await assert.rejects(
    advanceLiveSubmission({ ...env, job }),
  )

  await advanceLiveSubmission({ ...env, job })

  assert.equal(env.calls.submit, 2)
  assert.equal(env.calls.judge, 1)
  assert.equal(env.calls.report, 1)
})

test('failed report retries without running code again', async () => {
  const env = setup()
  const job = createJob()

  let failed = false
  const original = env.api.reportSubmission

  env.api.reportSubmission = async (...args) => {
    const result = await original(...args)

    if (!failed) {
      failed = true
      throw new Error('Network error')
    }

    return result
  }

  await assert.rejects(
    advanceLiveSubmission({ ...env, job }),
  )

  assert.equal(job.submissionId, '100')
  assert.ok(job.report)

  await advanceLiveSubmission({ ...env, job })

  assert.equal(env.calls.submit, 1)
  assert.equal(env.calls.judge, 1)
  assert.equal(env.calls.status, 1)
  assert.equal(env.calls.report, 2)
})

test('already finalized submission is not judged again', async () => {
  const env = setup()
  const job = createJob()

  env.api.submitCode = async () => finalized()

  const result = await advanceLiveSubmission({
    ...env,
    job,
  })

  assert.equal(result.judge_status, 'ACCEPTED')
  assert.equal(env.calls.judge, 0)
  assert.equal(env.calls.report, 0)
})

test('expired reservation is not judged again', async () => {
  const env = setup()
  const job = createJob()

  job.submissionId = '100'

  env.api.submissionStatus = async () =>
    finalized({
      judge_status: 'SYSTEM_ERROR',
      remaining_attempts: 3,
    })

  const result = await advanceLiveSubmission({
    ...env,
    job,
  })

  assert.equal(result.remaining_attempts, 3)
  assert.equal(env.calls.judge, 0)
  assert.equal(env.calls.report, 0)
})

test('runner failure is reported to server', async () => {
  const env = setup()
  const job = createJob()

  env.judge = async () => {
    throw new Error('Runner unavailable')
  }

  env.api.reportSubmission = async (_, id, result) => {
    assert.equal(id, '100')

    assert.ok(
      result.results.every(
        item => item.status === 'worker_error',
      ),
    )

    return finalized({
      judge_status: 'SYSTEM_ERROR',
      remaining_attempts: 3,
    })
  }

  const result = await advanceLiveSubmission({
    ...env,
    job,
  })

  assert.equal(result.remaining_attempts, 3)
})

test('aborted submission never sends a fake report', async () => {
  const env = setup()
  const job = createJob()

  const controller = new AbortController()

  env.judge = async () => {
    controller.abort()
    throw new Error('Aborted')
  }

  await assert.rejects(
    advanceLiveSubmission({
      ...env,
      job,
      signal: controller.signal,
    }),
  )

  assert.equal(env.calls.report, 0)
  assert.equal(job.running, false)
})

test('same job cannot run concurrently', async () => {
  const env = setup()
  const job = createJob()

  const first = advanceLiveSubmission({
    ...env,
    job,
  })

  await assert.rejects(
    advanceLiveSubmission({ ...env, job }),
    /already running/,
  )

  await first

  assert.equal(env.calls.judge, 1)
})

test('foreign submission response is rejected', async () => {
  const env = setup()
  const job = createJob()

  env.api.submitCode = async () =>
    snapshot({ match_id: '999' })

  await assert.rejects(
    advanceLiveSubmission({ ...env, job }),
  )

  assert.equal(env.calls.judge, 0)
})

test('UTF-8 output limit is enforced', () => {
  const result = normalizeJudgeReport({
    results: [
      {
        case_index: 0,
        status: 'ok',
        stdout: '가'.repeat(20000),
      },
    ],
  })

  assert.deepEqual(result.results[0], {
    case_index: 0,
    status: 'output_limit',
    stdout: '',
  })
})

test('invalid code and match ID are rejected', () => {
  assert.throws(() =>
    createSubmissionJob({
      matchId: '500',
      code: ' ',
      requestId: REQUEST_ID,
    }),
  )

  assert.throws(() =>
    createSubmissionJob({
      matchId: '9223372036854775808',
      code: 'print(1)',
      requestId: REQUEST_ID,
    }),
  )
})
