export function toLocalTime(timestamp, serverNow, receivedAt) {
  const target = Date.parse(timestamp)
  const server = Date.parse(serverNow)

  if (![target, server, receivedAt].every(Number.isFinite)) {
    throw new Error('Invalid server time')
  }

  return receivedAt + target - server
}

export function mapLiveProblem(problem) {
  const fields = [
    'title', 'description', 'input_description',
    'output_description', 'constraints', 'starter_code',
  ]

  if (
    !problem ||
    !fields.every(key => typeof problem[key] === 'string') ||
    !Array.isArray(problem.public_tests) ||
    !problem.public_tests.every(
      item =>
        typeof item?.input === 'string' &&
        typeof item?.output === 'string',
    )
  ) {
    throw new Error('Invalid public problem')
  }

  return {
    title: problem.title,
    description: problem.description,
    input: problem.input_description,
    output: problem.output_description,
    constraints: problem.constraints,
    starterCode: problem.starter_code,
    examples: problem.public_tests.map(
      ({ input, output }) => ({ input, output }),
    ),
  }
}
