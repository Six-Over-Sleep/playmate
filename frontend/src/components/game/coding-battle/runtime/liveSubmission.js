import { runBrowserJudge } from './browserJudge.js'

const MAX_ID = 9223372036854775807n
const CASE_COUNTS = new Set([7, 10, 13])
const MAX_STDOUT_BYTES = 32768

const FINAL_STATUSES = new Set([
  'ACCEPTED',
  'WRONG_ANSWER',
  'SYNTAX_ERROR',
  'RUNTIME_ERROR',
  'TIME_LIMIT',
  'MEMORY_LIMIT',
  'OUTPUT_LIMIT',
  'SYSTEM_ERROR',
  'CANCELLED',
])

function validId(value) {
  return typeof value === 'string' &&
    /^[1-9]\d{0,18}$/.test(value) &&
    BigInt(value) <= MAX_ID
}

export function createSubmissionJob({
  matchId,
  code,
  requestId = crypto.randomUUID(),
}) {
  if (!validId(matchId)) {
    throw new Error('Invalid match ID')
  }

  if (
    typeof code !== 'string' ||
    !code.trim() ||
    code.length > 30000 ||
    code.includes('\0')
  ) {
    throw new Error('Invalid Python code')
  }

  if (
    typeof requestId !== 'string' ||
    !/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i
      .test(requestId)
  ) {
    throw new Error('Invalid request ID')
  }

  // 같은 논리적 제출은 UUID와 원본 코드를 유지한다.
  return {
    matchId,
    requestId,
    code,
    submissionId: null,
    report: null,
    result: null,
    running: false,
  }
}

function validateResponse(result, job) {
  if (
    !result ||
    result.match_id !== job.matchId ||
    result.request_id !== job.requestId ||
    !validId(result.submission_id) ||
    (
      job.submissionId &&
      job.submissionId !== result.submission_id
    ) ||
    !Number.isInteger(result.remaining_attempts) ||
    result.remaining_attempts < 0 ||
    result.remaining_attempts > 3
  ) {
    throw new Error('Invalid submission response')
  }

  if (result.pending === true) {
    if (
      !['QUEUED', 'RUNNING'].includes(result.judge_status) ||
      !Array.isArray(result.cases) ||
      !CASE_COUNTS.has(result.cases.length) ||
      !result.cases.every(
        (item, index) =>
          item?.case_index === index &&
          typeof item.input === 'string' &&
          item.input.length <= 16000,
      )
    ) {
      throw new Error('Invalid pending submission')
    }
  } else if (
    result.pending !== false ||
    !FINAL_STATUSES.has(result.judge_status)
  ) {
    throw new Error('Invalid finalized submission')
  }

  return result
}

export function normalizeJudgeReport(report) {
  const encoder = new TextEncoder()

  return {
    results: report.results.map(result => {
      if (
        encoder.encode(result.stdout).length >
        MAX_STDOUT_BYTES
      ) {
        return {
          case_index: result.case_index,
          status: 'output_limit',
          stdout: '',
        }
      }

      return {
        case_index: result.case_index,
        status: result.status,
        stdout: result.stdout,
      }
    }),
  }
}

function runnerFailureReport(cases) {
  return {
    results: cases.map((_, index) => ({
      case_index: index,
      status: 'worker_error',
      stdout: '',
    })),
  }
}

function throwIfAborted(signal) {
  if (signal?.aborted) {
    throw new Error('Submission cancelled')
  }
}

export async function advanceLiveSubmission({
  api,
  job,
  runnerWindow,
  signal,
  onProgress,
  onState,
  judge = runBrowserJudge,
}) {
  if (job.running) {
    throw new Error('Submission already running')
  }

  if (job.result) return job.result

  job.running = true

  try {
    throwIfAborted(signal)

    // 제출 접수 응답 유실 시 동일 UUID로 다시 접수한다.
    const current = validateResponse(
      job.submissionId
        ? await api.submissionStatus(
            job.matchId,
            job.submissionId,
            signal,
          )
        : await api.submitCode(
            job.matchId,
            job.requestId,
            job.code,
            signal,
          ),
      job,
    )

    job.submissionId = current.submission_id

    throwIfAborted(signal)

    onState?.(current)

    // 이미 결과가 저장됐거나 예약이 만료됐다면 재채점하지 않는다.
    if (!current.pending) {
      job.result = current
      job.report = null
      return current
    }

    // 결과 보고가 실패했을 때는 이전 실행 결과를 유지한다.
    if (!job.report) {
      try {
        job.report = normalizeJudgeReport(
          await judge({
            runnerWindow,
            requestId: job.requestId,
            code: job.code,
            cases: current.cases,
            signal,
            onProgress,
            timeoutMs: 180000,
          }),
        )
      } catch (error) {
        throwIfAborted(signal)

        // 브라우저 실행 환경 장애를 서버에 보고한다.
        // 차감 여부는 서버에서 결정한다.
        job.report = runnerFailureReport(current.cases)
      }
    }

    throwIfAborted(signal)

    const result = validateResponse(
      await api.reportSubmission(
        job.matchId,
        job.submissionId,
        job.report,
        signal,
      ),
      job,
    )

    if (result.pending) {
      throw new Error('Submission still pending')
    }

    job.result = result
    job.report = null

    onState?.(result)

    return result

  } finally {
    job.running = false
  }
}
