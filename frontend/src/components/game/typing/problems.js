// IDs are permanent reward identities; edit code by increasing version, never by reassigning IDs.
import bank from '../../../../../shared/typingBank.json' with { type: 'json' }

export const typingLevels = bank.levels

export function shuffleTypingProblems(problems, previousProblem) {
  const shuffled = [...problems]
  for (let index = shuffled.length - 1; index > 0; index -= 1) {
    const otherIndex = Math.floor(Math.random() * (index + 1))
    const problem = shuffled[index]
    shuffled[index] = shuffled[otherIndex]
    shuffled[otherIndex] = problem
  }

  if (shuffled.length > 1 && shuffled[0] === previousProblem) {
    const otherIndex = 1 + Math.floor(Math.random() * (shuffled.length - 1))
    shuffled[0] = shuffled[otherIndex]
    shuffled[otherIndex] = previousProblem
  }

  return shuffled
}
