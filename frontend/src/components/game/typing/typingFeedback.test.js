import assert from 'node:assert/strict'
import test from 'node:test'
import { getTypingFeedback } from './typingFeedback.js'

test('an omitted character does not shift the rest of the example', () => {
  const result = getTypingFeedback('print(42)', 'pint(42)')
  assert.equal(result.complete, true)
  assert.equal(result.correct, 8)
  assert.equal(result.missing, 1)
  assert.equal(result.mistakes, 0)
  assert.equal(result.accuracy, 88.9)
  assert.equal(result.slots[1].missing, true)
  assert.equal(result.slots[2].entered, 'i')
})

test('an omitted line break still preserves the correctly typed indentation and next line', () => {
  const result = getTypingFeedback('if x:\n    f()', 'if x:    f()')
  assert.equal(result.complete, true)
  assert.equal(result.missing, 1)
  assert.equal(result.mistakes, 0)
  assert.equal(result.slots[5].missing, true)
  assert.equal(result.slots[10].entered, 'f')
})

test('extra and substituted letters count as mistakes without shifting correct letters', () => {
  const extra = getTypingFeedback('print(42)', 'priint(42)')
  assert.equal(extra.complete, true)
  assert.equal(extra.correct, 9)
  assert.equal(extra.mistakes, 1)
  assert.equal(extra.missing, 0)
  assert.equal(extra.accuracy, 90)

  const substituted = getTypingFeedback('print(42)', 'print(42가')
  assert.equal(substituted.complete, true)
  assert.equal(substituted.correct, 8)
  assert.equal(substituted.mistakes, 1)
  assert.equal(substituted.slots[8].entered, '가')
})

test('the alignment preserves typed characters in their input order', () => {
  const result = getTypingFeedback('abcdef', 'a@bcXef')
  const alignedInput = result.slots.map(slot => {
    const extras = slot.extras.map(extra => extra.character).join('')
    return extras + (slot.entered ?? '')
  }).join('')
  assert.equal(alignedInput, 'a@bcXef')
  assert.equal(result.missing, 0)
  assert.equal(result.mistakes, 2)
})

test('an unfinished prefix is left open until the player submits it', () => {
  const playing = getTypingFeedback('aaaa', 'aaa')
  assert.equal(playing.reached, 3)
  assert.equal(playing.complete, false)
  assert.equal(playing.missing, 0)

  const submitted = getTypingFeedback('aaaa', 'aaa', true)
  assert.equal(submitted.correct, 3)
  assert.equal(submitted.missing, 1)
  assert.equal(submitted.mistakes, 0)
  assert.equal(submitted.accuracy, 75)
})

test('an extra key matching a later letter does not move the live cursor past the expected letter', () => {
  const ambiguous = getTypingFeedback('port', 'pr')
  assert.equal(ambiguous.reached, 1)
  assert.equal(ambiguous.missing, 0)
  assert.deepEqual(ambiguous.slots[1].extras, [{ character: 'r', inputIndex: 1 }])

  const continued = getTypingFeedback('port', 'pro')
  assert.equal(continued.reached, 2)
  assert.equal(continued.slots[1].entered, 'o')
  assert.equal(getTypingFeedback('port', 'prort').mistakes, 1)
})

test('a following matching key confirms a skipped letter', () => {
  const result = getTypingFeedback('port', 'prt')
  assert.equal(result.complete, true)
  assert.equal(result.missing, 1)
  assert.equal(result.mistakes, 0)
  assert.equal(result.slots[1].missing, true)
})

test('a typo immediately before the final character does not prevent completion', () => {
  const result = getTypingFeedback('port', 'poxt')
  assert.equal(result.complete, true)
  assert.equal(result.correct, 3)
  assert.equal(result.mistakes, 1)
  assert.equal(result.missing, 0)
})

test('coincidental matches in a run of typos do not move the live caret', () => {
  const code = 'events = ["start", "read", "write"]'
  const prefix = 'events = '
  const typos = 'sfasfdfarsfadsfffd'
  for (let length = 1; length <= typos.length; length += 1) {
    const result = getTypingFeedback(code, prefix + typos.slice(0, length))
    assert.equal(result.reached, prefix.length)
    assert.equal(result.correct, prefix.length)
    assert.equal(result.missing, 0)
    assert.equal(result.mistakes, length)
  }
})

test('typing the expected sequence after a run of typos resumes from the same spot', () => {
  const code = 'events = ["start", "read", "write"]'
  const prefix = 'events = '
  const typos = 'sfasfdfarsfadsfffd'
  const result = getTypingFeedback(code, `${prefix}${typos}["start`)
  assert.equal(result.reached, `${prefix}["start`.length)
  assert.equal(result.mistakes, typos.length)
  assert.equal(result.slots[prefix.length].extras.map(extra => extra.character).join(''), typos)
  assert.equal(result.slots[prefix.length].entered, '[')
})
