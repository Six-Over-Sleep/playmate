import { createSubmissionJob } from './liveSubmission.js'

import {
  draftKey,
  isDraftWritingEnabled,
} from './liveBattleDraft.js'

function storageOrNull() {
  try {
    return globalThis.sessionStorage
  } catch {
    return null
  }
}

function validId(value) {
  return typeof value === 'string' &&
    /^[1-9]\d{0,18}$/.test(value) &&
    BigInt(value) <= 9223372036854775807n
}

export function submissionKey(memberId, matchId) {
  return `${draftKey(memberId, matchId)}:submission`
}

export function loadSavedSubmission(
  memberId,
  matchId,
  storage = storageOrNull(),
) {
  try {
    const data = JSON.parse(
      storage.getItem(
        submissionKey(memberId, matchId),
      ),
    )

    if (!data || data.version !== 1 ||
        data.matchId !== matchId) {
      return null
    }

    const job = createSubmissionJob({
      matchId,
      code: data.code,
      requestId: data.requestId,
    })

    if (data.submissionId !== null &&
        !validId(data.submissionId)) {
      return null
    }

    job.submissionId = data.submissionId
    job.restored = true

    return job

  } catch {
    return null
  }
}

export function saveSubmissionJob(
  memberId,
  job,
  storage = storageOrNull(),
) {
  if (!isDraftWritingEnabled()) return false

  try {
    createSubmissionJob({
      matchId: job.matchId,
      code: job.code,
      requestId: job.requestId,
    })

    if (job.submissionId !== null &&
        !validId(job.submissionId)) {
      return false
    }

    // 비공개 TC, 실행 출력, 판정 결과는 저장하지 않는다.
    storage.setItem(
      submissionKey(memberId, job.matchId),
      JSON.stringify({
        version: 1,
        matchId: job.matchId,
        requestId: job.requestId,
        submissionId: job.submissionId,
        code: job.code,
      }),
    )

    return true
  } catch {
    return false
  }
}

export function removeSavedSubmission(
  memberId,
  matchId,
  storage = storageOrNull(),
) {
  try {
    storage.removeItem(
      submissionKey(memberId, matchId),
    )
    return true
  } catch {
    return false
  }
}

export async function restoreSubmissionJob({
  api,
  matchId,
  submissionId,
  signal,
}) {
  if (!validId(matchId) || !validId(submissionId)) {
    throw new Error('Invalid recovery identifier')
  }

  const response = await api.submissionStatus(
    matchId,
    submissionId,
    signal,
  )

  if (
    response?.match_id !== matchId ||
    response?.submission_id !== submissionId
  ) {
    throw new Error('Invalid recovery response')
  }

  // 현재 에디터가 아니라 서버에 저장된 원본을 사용한다.
  const job = createSubmissionJob({
    matchId,
    code: response.source_code,
    requestId: response.request_id,
  })

  job.submissionId = submissionId

  return job
}
