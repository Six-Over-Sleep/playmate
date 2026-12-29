import test from 'node:test'
import assert from 'node:assert/strict'
import { createLiveFeed, createRefreshGate } from './gameOverviewLive.js'

function fixture() {
  const doc = Object.assign(new EventTarget(), { visibilityState: 'visible' })
  const win = new EventTarget()
  const sources = [], timers = new Map()
  let seq = 0
  const setTimer = (fn, delay) => { timers.set(++seq, { fn, delay }); return seq }
  const clearTimer = id => timers.delete(id)
  const open = () => { const s = Object.assign(new EventTarget(), { close() { this.closed = true } }); sources.push(s); return s }
  const feed = createLiveFeed({ document: doc, window: win, open, setTimer, clearTimer })
  return { feed, doc, win, sources, timers, setTimer, clearTimer }
}

test('two panels share one connection, refresh on event, close on last unsubscribe', () => {
  const { feed, sources, timers } = fixture()
  let a = 0, b = 0
  const unsubA = feed.subscribe(() => a++), unsubB = feed.subscribe(() => b++)
  assert.equal(sources.length, 1)
  sources[0].dispatchEvent(new Event('refresh'))
  assert.deepEqual([a,b], [1,1])
  unsubA(); assert.equal(sources[0].closed, undefined)
  unsubB(); assert.equal(sources[0].closed, true); assert.equal(timers.size, 0)
})

test('hidden tab stops streaming and timers; focus refreshes and reconnects', () => {
  const { feed, doc, sources, timers } = fixture()
  let n = 0
  const unsub = feed.subscribe(() => n++)
  doc.visibilityState = 'hidden'; doc.dispatchEvent(new Event('visibilitychange'))
  assert.equal(sources[0].closed, true); assert.equal(timers.size, 0)
  doc.visibilityState = 'visible'; doc.dispatchEvent(new Event('visibilitychange'))
  assert.equal(n, 1); assert.equal(sources.length, 2)
  unsub()
})

test('SSE failure keeps periodic fallback and schedules a reconnect', () => {
  const { feed, sources, timers } = fixture()
  let n = 0
  const unsub = feed.subscribe(() => n++)
  sources[0].onerror()
  assert.equal(sources[0].closed, true)
  const [key, timer] = [...timers].find(([, t]) => t.delay === 30000)
  timers.delete(key); timer.fn(); assert.equal(n, 1)
  const [rk, rt] = [...timers].find(([, t]) => t.delay === 15000)
  timers.delete(rk); rt.fn(); assert.equal(sources.length, 2)
  unsub()
})

test('refresh gate never overlaps requests and collapses bursts', async () => {
  let calls = 0, finish
  const gate = createRefreshGate(() => { calls++; return new Promise(resolve => { finish = resolve }) }, { gap: 0 })
  gate.refresh(); await Promise.resolve(); assert.equal(calls, 1)
  gate.refresh(); gate.refresh(); gate.refresh(); assert.equal(calls, 1)
  finish(); await new Promise(resolve => setImmediate(resolve)); assert.equal(calls, 2)
  gate.stop(); finish(); await new Promise(resolve => setImmediate(resolve)); assert.equal(calls, 2)
})
