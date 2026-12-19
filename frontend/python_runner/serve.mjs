import { createServer } from 'node:http'
import { createReadStream } from 'node:fs'
import { stat } from 'node:fs/promises'

const host = '127.0.0.1'
const port = 4174
const origin = `http://${host}:${port}`

const routes = new Map()

function route(path, file, type) {
  routes.set(path, {
    file: new URL(file, import.meta.url),
    type,
  })
}

// ========================================
// 1. 실행 환경 파일 등록
// ========================================

route('/', './index.html', 'text/html; charset=utf-8')
route('/runner.js', './runner.js', 'text/javascript; charset=utf-8')
route('/python.worker.js', './python.worker.js', 'text/javascript; charset=utf-8')
route('/runner.css', './runner.css', 'text/css; charset=utf-8')

// PLAYMATE iframe 연결 파일
route('/bridge.html', './bridge.html', 'text/html; charset=utf-8')
route('/bridge.js', './bridge.js', 'text/javascript; charset=utf-8')

// Pyodide 실행에 필요한 파일만 허용
for (const [name, type] of [
  ['pyodide.mjs', 'text/javascript'],
  ['pyodide.asm.mjs', 'text/javascript'],
  ['pyodide.asm.wasm', 'application/wasm'],
  ['pyodide-lock.json', 'application/json'],
  ['python_stdlib.zip', 'application/zip'],
]) {
  route(
    `/pyodide/${name}`,
    `../node_modules/pyodide/${name}`,
    type,
  )
}

// ========================================
// 2. Python Runner HTTP 서버
// ========================================

const server = createServer(async (req, res) => {
  const worker = req.url === '/python.worker.js'

  // 실행 환경 보안 정책
  res.setHeader(
    'Content-Security-Policy',
    [
      "default-src 'none'",
      "script-src 'self' 'wasm-unsafe-eval'",
      "style-src 'self'",
      "connect-src 'self'",
      worker ? "worker-src 'none'" : "worker-src 'self'",
      "frame-src 'none'",
      "object-src 'none'",
      "base-uri 'none'",
      "form-action 'none'",
      'frame-ancestors http://localhost:5173',
    ].join('; '),
  )

  res.setHeader('X-Content-Type-Options', 'nosniff')
  res.setHeader('Referrer-Policy', 'no-referrer')
  res.setHeader('Cross-Origin-Resource-Policy', 'same-origin')

  // 기본적으로 캐싱 금지
  res.setHeader('Cache-Control', 'no-store')

  // ========================================
  // 3. 요청 검증
  // ========================================

  // 허용된 Host만 접근 가능
  if (req.headers.host !== `${host}:${port}`) {
    res.writeHead(403).end('Forbidden')
    return
  }

  // 정적 파일 조회 이외의 요청 차단
  if (!['GET', 'HEAD'].includes(req.method)) {
    res.writeHead(405, {
      Allow: 'GET, HEAD',
    }).end('Method not allowed')

    return
  }

  // 등록된 경로만 접근 허용
  const entry = routes.get(req.url)

  if (!entry) {
    res.writeHead(404).end('Not found')
    return
  }

  // ========================================
  // 4. 정적 파일 및 캐시 처리
  // ========================================

  try {
    const info = await stat(entry.file)

    if (!info.isFile()) {
      res.writeHead(404).end('Not found')
      return
    }

    // Pyodide 정적 실행 리소스만 캐싱 허용
    const isRuntimeAsset =
      req.url.startsWith('/pyodide/')

    if (isRuntimeAsset) {
      // 파일 크기 및 수정 시각 기반 ETag 생성
      const etag =
        `W/"${info.size.toString(16)}-${Math.trunc(info.mtimeMs).toString(16)}"`

      res.setHeader(
        'Cache-Control',
        'private, no-cache',
      )

      res.setHeader('ETag', etag)

      res.setHeader(
        'Last-Modified',
        info.mtime.toUTCString(),
      )

      // 브라우저가 보유한 캐시의 ETag 확인
      const clientEtags = String(
        req.headers['if-none-match'] ?? '',
      )
        .split(',')
        .map(value => value.trim())

      // GET/HEAD 요청의 ETag 약한 비교
      const normalizedETag = etag.replace(/^W\//, '')

      const cacheValid = clientEtags.some(value =>
        value === '*' ||
        value.replace(/^W\//, '') === normalizedETag
      )

      // 변경되지 않은 파일은 재전송하지 않음
      if (cacheValid) {
        res.writeHead(304).end()
        return
      }
    }

    // 정상 파일 응답
    res.writeHead(200, {
      'Content-Type': entry.type,
      'Content-Length': info.size,
    })

    // HEAD 요청은 헤더만 반환
    if (req.method === 'HEAD') {
      res.end()
      return
    }

    // 대용량 WASM 파일도 스트리밍 방식으로 제공
    const stream = createReadStream(entry.file)

    stream.on('error', () => res.destroy())
    res.on('close', () => stream.destroy())

    stream.pipe(res)
  } catch (error) {
    console.error(
      `[Python Runner] ${req.method} ${req.url}:`,
      error.message,
    )

    if (!res.headersSent) {
      // 파일 제공 실패 응답은 캐싱하지 않음
      res.setHeader('Cache-Control', 'no-store')
      res.removeHeader('ETag')
      res.removeHeader('Last-Modified')

      const missingFile =
        error.code === 'ENOENT' ||
        error.code === 'ENOTDIR'

      res.writeHead(missingFile ? 404 : 500).end(
        missingFile
          ? 'Missing runtime asset'
          : 'Internal server error',
      )
    } else {
      res.destroy()
    }
  }
})

// ========================================
// 5. 서버 오류 처리 및 실행
// ========================================

server.on('error', error => {
  console.error(
    '[Python Runner] Server error:',
    error.message,
  )

  process.exitCode = 1
})

server.listen(port, host, () => {
  console.log(`Python runner: ${origin}`)
  console.log('Runtime asset caching: enabled')
  console.log('Security policy: enabled')
})