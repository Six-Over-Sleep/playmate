// 개발용 예시 문제 전용. 실제 경기에서는 서버가 채점합니다.

const HIDDEN_CASES = [
  ['0 0', '0'],
  ['-5 -7', '-12'],
  ['1000 1000', '2000'],
  ['-1000 1000', '0'],
  ['17 23', '40'],
  ['-1000 -1000', '-2000'],
  ['999 -1', '998'],
  ['1 -999', '-998'],
  ['0 42', '42'],
  ['-73 19', '-54'],
]

const CASE_COUNTS = {
  easy: [2, 5],
  normal: [3, 7],
  hard: [3, 10],
}

const SYSTEM_STATUSES = new Set([
  'invalid_input',
  'init_timeout',
  'init_error',
  'worker_error',
  'cancelled',
])

const STATUS_MAPPING = {
  syntax_error: 'SYNTAX_ERROR',
  runtime_error: 'RUNTIME_ERROR',
  timeout: 'TIME_LIMIT',
  output_limit: 'OUTPUT_LIMIT',
}

export function getDemoExamples(difficulty, examples) {
  if (!Object.hasOwn(CASE_COUNTS, difficulty)) {
    throw new TypeError('Invalid difficulty')
  }

  return difficulty === 'easy'
    ? [...examples]
    : [
        ...examples,
        { input: '12 15', output: '27' },
      ]
}

export function buildDemoCases(difficulty, examples) {
  if (!Object.hasOwn(CASE_COUNTS, difficulty)) {
    throw new TypeError('Invalid difficulty')
  }

  const [publicCount, hiddenCount] =
    CASE_COUNTS[difficulty]

  if (examples.length !== publicCount) {
    throw new TypeError('Invalid public cases')
  }

  const hidden = HIDDEN_CASES
    .slice(0, hiddenCount)
    .map(([input, output]) => ({
      input,
      output,
    }))

  return [...examples, ...hidden].map(
    (item, index) => ({
      case_index: index,
      input: item.input,
      output: item.output,
    }),
  )
}

function normalizeOutput(value) {
  return value
    .replace(/\r\n?/g, '\n')
    .replace(/[ \t\n\v\f]+$/g, '')
}

export function evaluateDemoReport(cases, report) {
  if (
    !Array.isArray(report?.results) ||
    report.results.length !== cases.length
  ) {
    throw new TypeError('Invalid judge report')
  }

  const results = report.results

  if (results.some(
    result => SYSTEM_STATUSES.has(result.status),
  )) {
    return {
      judge_status: 'SYSTEM_ERROR',
      passed_count: 0,
      total_count: cases.length,
      charge_attempt: false,
    }
  }

  let passed = 0
  let firstFailure = null

  results.forEach((result, index) => {
    if (
      result.case_index !== index ||
      typeof result.stdout !== 'string'
    ) {
      throw new TypeError('Invalid case result')
    }

    if (result.status !== 'ok') {
      const failure = STATUS_MAPPING[result.status]

      if (!failure) {
        throw new TypeError('Invalid runner status')
      }

      firstFailure ??= failure
      return
    }

    if (
      normalizeOutput(result.stdout) ===
      normalizeOutput(cases[index].output)
    ) {
      passed++
    } else {
      firstFailure ??= 'WRONG_ANSWER'
    }
  })

  return {
    judge_status: firstFailure ?? 'ACCEPTED',
    passed_count: passed,
    total_count: cases.length,
    charge_attempt: true,
  }
}