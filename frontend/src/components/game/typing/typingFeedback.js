export function getTypingFeedback(code, input) {
  const expected = [...code]
  const total = expected.length
  const typed = [...input].slice(0, total)
  const correct = typed.filter((character, index) => character === expected[index]).length

  return {
    typed,
    total,
    correct,
    mistakes: typed.length - correct,
    accuracy: total ? Math.round((correct / total) * 1000) / 10 : 0,
    complete: total > 0 && typed.length === total,
  }
}
