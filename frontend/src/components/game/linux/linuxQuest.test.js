import assert from 'node:assert/strict'
import { test } from 'node:test'

import { parseAnsi, stripAnsi } from './ansi.js'
import { complete, normalizePath } from './completion.js'
import { createLocalDriver, createOfficialDriver, LOCAL_HISTORY_LIMIT } from './driver.js'
import { requestId } from './ids.js'

const files = [
  { path: '/home/player/projects', name: 'projects', type: 'dir' },
  { path: '/home/player/project-notes.md', name: 'project-notes.md', type: 'file' },
  { path: '/home/player/.bashrc', name: '.bashrc', type: 'file' },
  { path: '/home/player/my notes.txt', name: 'my notes.txt', type: 'file' },
  { path: '/home/player/projects/app', name: 'app', type: 'dir' },
  { path: '/var/log', name: 'log', type: 'dir' },
  { path: '/var/log/syslog', name: 'syslog', type: 'file' },
]
const ctx = { commands: ['cat', 'cd', 'chmod', 'cp', 'ls'], files, cwd: '/home/player' }

test('parseAnsi turns color codes into classes', () => {
  const segments = parseAnsi('\x1b[01;34mdir\x1b[0m file')
  assert.deepEqual(segments, [
    { text: 'dir', className: 'ansi-fg-34 ansi-bold' },
    { text: ' file', className: '' },
  ])
})

test('parseAnsi keeps HTML as plain text and strips other escapes', () => {
  assert.equal(stripAnsi('<script>alert(1)</script>\x1b[2J\x07'), '<script>alert(1)</script>')
  assert.equal(parseAnsi('<b>x</b>')[0].text, '<b>x</b>')
})

test('normalizePath handles ~, . and ..', () => {
  assert.equal(normalizePath('~/projects/../a', '/'), '/home/player/a')
  assert.equal(normalizePath('../../..', '/home/player'), '/')
  assert.equal(normalizePath('./x', '/var'), '/var/x')
})

test('complete finishes unique command and lists ambiguous ones', () => {
  assert.deepEqual(complete('l', ctx), { text: 'ls ', options: [] })
  const many = complete('c', ctx)
  assert.equal(many.text, 'c')
  assert.deepEqual(many.options, ['cat', 'cd', 'chmod', 'cp'])
  assert.equal(complete('ls | ca', ctx).text, 'ls | cat ')
})

test('complete paths, directories, hidden files and spaces', () => {
  assert.equal(complete('cd proj', ctx).text, 'cd project')
  assert.deepEqual(complete('cd proj', ctx).options, ['project-notes.md', 'projects/'])
  assert.equal(complete('cd projects/a', ctx).text, 'cd projects/app/')
  assert.equal(complete('cat /var/log/sy', ctx).text, 'cat /var/log/syslog ')
  assert.equal(complete('cat .ba', ctx).text, 'cat .bashrc ')
  assert.equal(complete('cat my', ctx).text, 'cat my\\ notes.txt ')
  assert.deepEqual(complete('cat zzz', ctx), { text: 'cat zzz', options: [] })
})

test('requestId returns UUID v4', () => {
  assert.match(requestId(), /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/)
})

test('official driver sends only input and a request id', async () => {
  const calls = []
  const api = {
    command: async (...args) => { calls.push(['command', ...args]); return { view: { output: 'ok' } } },
    hint: async (...args) => { calls.push(['hint', ...args]); return { view: {} } },
  }
  const driver = createOfficialDriver(api, { run_id: 7 })
  const res = await driver.command('pwd')
  assert.equal(res.view.output, 'ok')
  assert.deepEqual(calls[0], ['command', 7, 'pwd'])
  assert.equal(driver.official, true)
})

test('local driver replays history through the practice API and resets', async () => {
  const sent = []
  const api = {
    practice: async (payload) => {
      sent.push(structuredClone(payload))
      const entries = [...payload.history, ...(payload.entry ? [payload.entry] : [])]
      return { view: { output: '' }, result: null, entries }
    },
  }
  const driver = createLocalDriver(api, { mode: 'PRACTICE' })
  await driver.command('mkdir lab')
  await driver.command('ls')
  assert.deepEqual(sent[1].history, [{ kind: 'command', text: 'mkdir lab' }])
  await driver.reset()
  assert.deepEqual(driver.history(), [])
  assert.equal(driver.official, false)
})

test('local driver enforces history limit', async () => {
  const api = { practice: async () => ({ entries: [] }) }
  const history = Array.from({ length: LOCAL_HISTORY_LIMIT }, () => ({ kind: 'command', text: 'true' }))
  const driver = createLocalDriver(api, { mode: 'PRACTICE' }, history)
  await assert.rejects(driver.command('pwd'), (error) => error.code === 'LOCAL_HISTORY_LIMIT')
})

test('play screen stays on the common game URL (/growth/game/linux?play=1)', async () => {
  const { getGrowthView, GAME_IDS } = await import('../../quiz/growthNavigation.js')
  assert.ok(GAME_IDS.includes('linux'))
  // 공통 라우팅이 ?play=1 을 무시하고 리눅스 게임을 그대로 연결해야 새로고침·뒤로 가기가 동작한다.
  assert.deepEqual(getGrowthView('/growth/game/linux', '?play=1'), { section: 'game', tab: 'list', gameId: 'linux' })
  assert.deepEqual(getGrowthView('/growth/game/linux', ''), { section: 'game', tab: 'list', gameId: 'linux' })
})
