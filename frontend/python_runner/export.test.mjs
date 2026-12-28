import test from 'node:test'
import assert from 'node:assert/strict'

import {
  mkdtemp,
  readdir,
  readFile,
  rm,
} from 'node:fs/promises'

import { tmpdir } from 'node:os'
import { join } from 'node:path'

import {
  ASSETS,
  buildHeaders,
  exportRunner,
} from './export.mjs'

const APP = 'https://playmate.example.com'
const RUNNER = 'https://runner.example.net'

test('production package contains only approved assets', async () => {
  const temp = await mkdtemp(
    join(tmpdir(), 'playmate-runner-test-'),
  )

  try {
    const outputDir = join(temp, 'bundle')

    const manifest = await exportRunner({
      appOrigin: APP,
      runnerOrigin: RUNNER,
      outputDir,
    })

    const assets = join(outputDir, 'assets')

    assert.equal(Object.keys(manifest.assets).length, 8)

    assert.deepEqual(
      (await readdir(assets)).sort(),
      [
        'bridge.html',
        'bridge.js',
        'pyodide',
        'python.worker.js',
      ],
    )

    const bridge = await readFile(
      join(assets, 'bridge.js'),
      'utf8',
    )

    assert.ok(
      bridge.includes(`const APP_ORIGIN = "${APP}"`),
    )

    assert.ok(
      !bridge.includes('http://localhost:5173'),
    )

    assert.equal(
      manifest.assets['pyodide/pyodide.asm.wasm'].contentType,
      'application/wasm',
    )

    assert.equal(
      Object.keys(ASSETS).length,
      Object.keys(manifest.assets).length,
    )

  } finally {
    await rm(temp, {
      recursive: true,
      force: true,
    })
  }
})

test('iframe parent origin is explicitly restricted', () => {
  const headers = buildHeaders(APP)

  assert.ok(
    headers['Content-Security-Policy']
      .includes(`frame-ancestors ${APP}`),
  )
})

test('worker policy blocks nested worker creation', () => {
  const headers = buildHeaders(APP, true)

  assert.ok(
    headers['Content-Security-Policy']
      .includes("worker-src 'none'"),
  )
})

test('runner security headers are present', () => {
  const headers = buildHeaders(APP)

  assert.equal(
    headers['X-Content-Type-Options'],
    'nosniff',
  )

  assert.equal(
    headers['Referrer-Policy'],
    'no-referrer',
  )

  assert.equal(
    headers['Cache-Control'],
    'no-store',
  )
})

test('unsafe production origin is rejected', async () => {
  await assert.rejects(
    exportRunner({
      appOrigin: APP,
      runnerOrigin: APP,
      outputDir: 'unused-test-output',
    }),
    /Distinct HTTPS/,
  )
})

test('existing export directory cannot be overwritten', async () => {
  const temp = await mkdtemp(
    join(tmpdir(), 'playmate-runner-test-'),
  )

  try {
    await assert.rejects(
      exportRunner({
        appOrigin: APP,
        runnerOrigin: RUNNER,
        outputDir: temp,
      }),
      { code: 'EEXIST' },
    )

  } finally {
    await rm(temp, {
      recursive: true,
      force: true,
    })
  }
})
