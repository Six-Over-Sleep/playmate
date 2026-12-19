import test from 'node:test'
import assert from 'node:assert/strict'

import {
  RESUME_KEY,
  rememberMatch,
  loadMatchPointer,
  forgetMatch,
  recoverRememberedLobby,
} from './liveBattleResume.js'

import { clearDrafts } from './liveBattleDraft.js'

function createStorage() {
  const data = new Map()

  return {
    get length() { return data.size },
    key: index => [...data.keys()][index] ?? null,
    getItem: key => data.get(key) ?? null,
    setItem: (key, value) => data.set(key, value),
    removeItem: key => data.delete(key),
  }
}

function snapshot(changes = {}) {
  return {
    match_id: '500',
    state: 'finished',
    players: [
      { member_id: '10', is_me: true },
      { member_id: '20', is_me: false },
    ],
    ...changes,
  }
}

test('finished match pointer survives reload', () => {
  const storage = createStorage()

  assert.equal(rememberMatch(snapshot(), storage), true)

  assert.deepEqual(loadMatchPointer(storage), {
    memberId: '10',
    matchId: '500',
  })
})

test('active match can be remembered', () => {
  const storage = createStorage()

  assert.equal(
    rememberMatch(snapshot({ state: 'playing' }), storage),
    true,
  )
})

test('new match replaces previous match pointer', () => {
  const storage = createStorage()

  rememberMatch(snapshot(), storage)
  rememberMatch(snapshot({ match_id: '501' }), storage)

  assert.equal(loadMatchPointer(storage).matchId, '501')
})

test('home clears result recovery pointer', () => {
  const storage = createStorage()

  rememberMatch(snapshot(), storage)
  forgetMatch(storage)

  assert.equal(loadMatchPointer(storage), null)
})

test('logout clears result recovery pointer', () => {
  const storage = createStorage()

  storage.setItem('playmate-section', 'growth')
  rememberMatch(snapshot(), storage)

  clearDrafts(storage)

  assert.equal(loadMatchPointer(storage), null)
  assert.equal(storage.getItem('playmate-section'), 'growth')
})

test('private result data is not persisted', () => {
  const storage = createStorage()

  rememberMatch(snapshot({
    solution_code: 'PRIVATE SOLUTION',
    explanation: 'PRIVATE EXPLANATION',
    opponent_code: 'PRIVATE CODE',
  }), storage)

  const raw = storage.getItem(RESUME_KEY)

  assert.equal(raw.includes('PRIVATE'), false)

  assert.deepEqual(
    Object.keys(JSON.parse(raw)).sort(),
    ['matchId', 'memberId', 'version'],
  )
})

test('finished match is recovered from server', async () => {
  const storage = createStorage()

  rememberMatch(snapshot(), storage)

  const lobby = await recoverRememberedLobby({
    storage,
    api: {
      lobby: async id => {
        assert.equal(id, '500')
        return snapshot()
      },
    },
  })

  assert.equal(lobby.state, 'finished')
})

test('cancelled match is recovered from server', async () => {
  const storage = createStorage()

  rememberMatch(snapshot(), storage)

  const lobby = await recoverRememberedLobby({
    storage,
    api: {
      lobby: async () => snapshot({
        state: 'cancelled',
      }),
    },
  })

  assert.equal(lobby.state, 'cancelled')
})

test('foreign member recovery is blocked', async () => {
  const storage = createStorage()

  rememberMatch(snapshot(), storage)

  const lobby = await recoverRememberedLobby({
    storage,
    api: {
      lobby: async () => snapshot({
        players: [
          { member_id: '10', is_me: false },
          { member_id: '20', is_me: true },
        ],
      }),
    },
  })

  assert.equal(lobby, null)
  assert.equal(loadMatchPointer(storage), null)
})

test('unknown match clears recovery pointer', async () => {
  const storage = createStorage()

  rememberMatch(snapshot(), storage)

  const lobby = await recoverRememberedLobby({
    storage,
    api: {
      lobby: async () => {
        throw Object.assign(new Error('Not found'), {
          status: 404,
        })
      },
    },
  })

  assert.equal(lobby, null)
  assert.equal(loadMatchPointer(storage), null)
})

test('temporary failure preserves recovery pointer', async () => {
  const storage = createStorage()

  rememberMatch(snapshot(), storage)

  await assert.rejects(recoverRememberedLobby({
    storage,
    api: {
      lobby: async () => {
        throw Object.assign(new Error('Unavailable'), {
          status: 503,
        })
      },
    },
  }))

  assert.equal(loadMatchPointer(storage).matchId, '500')
})

test('invalid storage data is ignored', () => {
  const storage = createStorage()

  storage.setItem(RESUME_KEY, '{"version":999}')

  assert.equal(loadMatchPointer(storage), null)
})

test('unavailable storage does not crash recovery', async () => {
  assert.equal(rememberMatch(snapshot(), null), false)

  assert.equal(await recoverRememberedLobby({
    storage: null,
    api: {},
  }), null)
})

test('invalid match IDs are not stored', () => {
  const storage = createStorage()

  for (const id of ['', '-1', '../500', '9223372036854775808']) {
    assert.equal(
      rememberMatch(snapshot({ match_id: id }), storage),
      false,
    )
  }
})
