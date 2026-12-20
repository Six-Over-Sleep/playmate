const MAX_SKIPPED_FOR_LIVE_MATCH = 4

function findLiveMatch(expected, typed, row, column) {
  const lastRow = Math.min(row + MAX_SKIPPED_FOR_LIVE_MATCH, expected.length - 1)

  // Commit the earliest confirmed match, so adding a key cannot replace
  // earlier decisions with a different alignment somewhere farther ahead.
  for (let end = column; end < typed.length; end += 1) {
    let best = null
    for (let nextRow = row; nextRow <= lastRow; nextRow += 1) {
      for (let length = 1; length <= 3; length += 1) {
        const nextColumn = end - length + 1
        if (nextColumn < column || nextRow + length > expected.length) continue

        const skipped = nextRow - row
        const typedGap = nextColumn - column
        const edits = Math.max(skipped, typedGap)
        if (edits === 0) continue

        const oneExtra = skipped === 0 && typedGap === 1
        const replacementBeforeLast = skipped === 1 && typedGap === 1 && nextRow === expected.length - 1
        const required = oneExtra || replacementBeforeLast ? 1 : edits === 1 ? 2 : 3
        if (length !== required || (best && edits >= best.edits)) continue

        const exactMatch = typed.slice(nextColumn, end + 1).every(
          (character, index) => character === expected[nextRow + index],
        )
        if (exactMatch) best = { row: nextRow, column: nextColumn, edits }
      }
    }
    if (best) return best
  }
  return null
}

function alignLiveInput(expected, typed, slots) {
  let row = 0
  let column = 0

  while (row < expected.length && column < typed.length) {
    const match = expected[row] === typed[column]
    const finalKey = row === expected.length - 1 && column === typed.length - 1
    if (match || finalKey) {
      Object.assign(slots[row], { entered: typed[column], inputIndex: column })
      row += 1
      column += 1
      continue
    }

    const next = findLiveMatch(expected, typed, row, column)
    if (!next) break

    while (row < next.row && column < next.column) {
      Object.assign(slots[row], { entered: typed[column], inputIndex: column })
      row += 1
      column += 1
    }
    while (row < next.row) {
      slots[row].missing = true
      row += 1
    }
    while (column < next.column) {
      slots[row].extras.push({ character: typed[column], inputIndex: column })
      column += 1
    }
  }

  while (column < typed.length) {
    slots[row].extras.push({ character: typed[column], inputIndex: column })
    column += 1
  }
  return row
}

function alignSubmittedInput(expected, typed, slots) {
  // Minimize edits, then prefer the alignment with the most exact matches.
  const edit = Math.max(expected.length, typed.length) + 1
  const scores = Array.from({ length: expected.length + 1 }, () => new Int32Array(typed.length + 1))

  for (let row = 0; row <= expected.length; row += 1) scores[row][0] = row * edit
  for (let column = 0; column <= typed.length; column += 1) scores[0][column] = column * edit

  for (let row = 1; row <= expected.length; row += 1) {
    for (let column = 1; column <= typed.length; column += 1) {
      const same = expected[row - 1] === typed[column - 1]
      scores[row][column] = Math.min(
        scores[row - 1][column - 1] + (same ? -1 : edit),
        scores[row - 1][column] + edit,
        scores[row][column - 1] + edit,
      )
    }
  }

  let row = expected.length
  let column = typed.length
  while (row || column) {
    const score = scores[row][column]
    const same = row > 0 && column > 0 && expected[row - 1] === typed[column - 1]
    if (row > 0 && column > 0 && score === scores[row - 1][column - 1] + (same ? -1 : edit)) {
      Object.assign(slots[row - 1], { entered: typed[column - 1], inputIndex: column - 1 })
      row -= 1
      column -= 1
    } else if (column > 0 && score === scores[row][column - 1] + edit) {
      slots[row].extras.unshift({ character: typed[column - 1], inputIndex: column - 1 })
      column -= 1
    } else {
      slots[row - 1].missing = true
      row -= 1
    }
  }
  return expected.length
}

export function getTypingFeedback(code, input, submitted = false) {
  const expected = [...code]
  const total = expected.length
  const typed = [...input]
  const slots = Array.from({ length: total + 1 }, () => ({ extras: [] }))
  const reached = submitted
    ? alignSubmittedInput(expected, typed, slots)
    : alignLiveInput(expected, typed, slots)
  let correct = 0
  let missing = 0
  let mistakes = 0
  let extras = 0

  slots.forEach((slot, index) => {
    if (slot.missing) missing += 1
    if (slot.entered !== undefined) {
      if (slot.entered === expected[index]) correct += 1
      else mistakes += 1
    }
    extras += slot.extras.length
  })

  return {
    slots,
    total,
    reached,
    enteredCount: typed.length,
    correct,
    missing,
    mistakes: mistakes + extras,
    accuracy: total ? Math.round((correct / (total + extras)) * 1000) / 10 : 0,
    complete: total > 0 && reached === total,
  }
}
