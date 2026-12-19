export function getTypingFeedback(code, input) {
  let matched = 0
  while (matched < input.length && code[matched] === input[matched]) {
    matched += 1
  }

  if (matched === input.length) {
    return { matched, mistake: null, complete: matched === code.length }
  }

  const matchedCode = code.slice(0, matched)
  const line = matchedCode.split('\n').length
  const column = matched - matchedCode.lastIndexOf('\n')

  return { matched, mistake: { line, column }, complete: false }
}
