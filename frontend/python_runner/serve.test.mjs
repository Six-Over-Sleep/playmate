import test from 'node:test'
import assert from 'node:assert/strict'
import { request } from 'node:http'

const HOST = '127.0.0.1'
const PORT = 4174

const WASM_PATH = '/pyodide/pyodide.asm.wasm'

function sendRequest(path, options = {}) {
  return new Promise((resolve, reject) => {
    const req = request({
      hostname: HOST,
      port: PORT,
      path,
      method: options.method ?? 'HEAD',
      headers: options.headers ?? {},
    }, response => {
      const chunks = []

      response.on('data', chunk => {
        chunks.push(chunk)
      })

      response.on('error', reject)

      response.on('end', () => {
        resolve({
          status: response.statusCode,
          headers: response.headers,
          body: Buffer.concat(chunks),
        })
      })
    })

    req.setTimeout(5000, () => {
      req.destroy(new Error('Request timeout'))
    })

    req.on('error', reject)
    req.end()
  })
}

test('Runner 메인 페이지 접근 성공', async () => {
  const result = await sendRequest('/', {
    method: 'GET',
  })

  assert.equal(result.status, 200)
  assert.match(
    result.headers['content-type'],
    /text\/html/,
  )
  assert.match(
    result.body.toString(),
    /Python Runner/,
  )
})

test('Bridge HTML 및 JavaScript 제공', async () => {
  for (const path of [
    '/bridge.html',
    '/bridge.js',
  ]) {
    const result = await sendRequest(path)

    assert.equal(result.status, 200)
    assert.equal(
      result.headers['cache-control'],
      'no-store',
    )
  }
})

test('Pyodide 필수 실행 파일 제공', async () => {
  const files = [
    'pyodide.mjs',
    'pyodide.asm.mjs',
    'pyodide.asm.wasm',
    'pyodide-lock.json',
    'python_stdlib.zip',
  ]

  for (const file of files) {
    const result = await sendRequest(
      `/pyodide/${file}`,
    )

    assert.equal(result.status, 200)
    assert.ok(
      Number(result.headers['content-length']) > 0,
    )
  }
})

test('WASM MIME 타입 및 ETag 검증', async () => {
  const result = await sendRequest(WASM_PATH)

  assert.equal(result.status, 200)

  assert.equal(
    result.headers['content-type'],
    'application/wasm',
  )

  assert.equal(
    result.headers['cache-control'],
    'private, no-cache',
  )

  assert.ok(result.headers.etag)
  assert.ok(result.headers['last-modified'])
})

test('일치하는 ETag는 304를 반환한다', async () => {
  const first = await sendRequest(WASM_PATH)

  assert.ok(first.headers.etag)

  const second = await sendRequest(WASM_PATH, {
    headers: {
      'If-None-Match': first.headers.etag,
    },
  })

  assert.equal(second.status, 304)
  assert.equal(second.body.length, 0)
})

test('변경된 ETag는 200을 반환한다', async () => {
  const result = await sendRequest(WASM_PATH, {
    headers: {
      'If-None-Match': '"outdated-etag"',
    },
  })

  assert.equal(result.status, 200)
})

test('HEAD 요청은 본문을 반환하지 않는다', async () => {
  const result = await sendRequest(WASM_PATH)

  assert.equal(result.status, 200)
  assert.equal(result.body.length, 0)
})

test('등록되지 않은 경로는 차단한다', async () => {
  const result = await sendRequest('/unknown')

  assert.equal(result.status, 404)
})

test('API 접근을 허용하지 않는다', async () => {
  const result = await sendRequest('/api/members')

  assert.equal(result.status, 404)
})

test('상위 디렉터리 접근을 차단한다', async () => {
  for (const path of [
    '/../package.json',
    '/%2e%2e/package.json',
    '/.env',
    '/package.json',
    '/node_modules/pyodide/package.json',
  ]) {
    const result = await sendRequest(path)

    assert.equal(result.status, 404)
  }
})

test('POST 요청은 차단한다', async () => {
  const result = await sendRequest('/', {
    method: 'POST',
  })

  assert.equal(result.status, 405)
  assert.equal(result.headers.allow, 'GET, HEAD')
})

test('허용되지 않은 Host는 차단한다', async () => {
  const result = await sendRequest('/', {
    headers: {
      Host: 'invalid.example',
    },
  })

  assert.equal(result.status, 403)
})

test('기본 보안 헤더가 존재한다', async () => {
  const result = await sendRequest('/bridge.html')

  assert.equal(
    result.headers['x-content-type-options'],
    'nosniff',
  )

  assert.equal(
    result.headers['referrer-policy'],
    'no-referrer',
  )

  assert.equal(
    result.headers['cross-origin-resource-policy'],
    'same-origin',
  )
})

test('iframe은 허용된 PLAYMATE Origin으로 제한한다', async () => {
  const result = await sendRequest('/bridge.html')

  const csp =
    result.headers['content-security-policy']

  assert.ok(csp)

  assert.match(
    csp,
    /frame-ancestors http:\/\/localhost:5173/,
  )

  assert.match(csp, /default-src 'none'/)
  assert.match(csp, /connect-src 'self'/)
  assert.match(csp, /form-action 'none'/)
})

test('Python Worker의 하위 Worker 생성을 차단한다', async () => {
  const result = await sendRequest(
    '/python.worker.js',
  )

  const csp =
    result.headers['content-security-policy']

  assert.ok(csp)
  assert.match(csp, /worker-src 'none'/)
  assert.match(csp, /connect-src 'self'/)
  assert.match(csp, /object-src 'none'/)
})