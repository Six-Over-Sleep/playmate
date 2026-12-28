import {
  mkdir,
  readFile,
  writeFile,
  copyFile,
  stat,
} from 'node:fs/promises'

import { resolve, join } from 'node:path'

import {
  fileURLToPath,
  pathToFileURL,
} from 'node:url'

import { parseArgs } from 'node:util'

import {
  isHttpsOrigin,
  resolveRunnerOrigin,
} from '../src/components/game/coding-battle/runtime/runnerOrigin.js'


const FRONTEND_ROOT = fileURLToPath(
  new URL('../', import.meta.url),
)

const BRIDGE_ORIGIN =
  "const APP_ORIGIN = 'http://localhost:5173'"

export const ASSETS = Object.freeze({
  'bridge.html': [
    'python_runner/bridge.html',
    'text/html; charset=utf-8',
  ],

  'bridge.js': [
    'python_runner/bridge.js',
    'text/javascript; charset=utf-8',
  ],

  'python.worker.js': [
    'python_runner/python.worker.js',
    'text/javascript; charset=utf-8',
  ],

  'pyodide/pyodide.mjs': [
    'node_modules/pyodide/pyodide.mjs',
    'text/javascript',
  ],

  'pyodide/pyodide.asm.mjs': [
    'node_modules/pyodide/pyodide.asm.mjs',
    'text/javascript',
  ],

  'pyodide/pyodide.asm.wasm': [
    'node_modules/pyodide/pyodide.asm.wasm',
    'application/wasm',
  ],

  'pyodide/pyodide-lock.json': [
    'node_modules/pyodide/pyodide-lock.json',
    'application/json',
  ],

  'pyodide/python_stdlib.zip': [
    'node_modules/pyodide/python_stdlib.zip',
    'application/zip',
  ],
})


export function buildHeaders(appOrigin, worker = false) {
  if (!isHttpsOrigin(appOrigin)) {
    throw new Error('Invalid application origin')
  }

  return {
    'Content-Security-Policy': [
      "default-src 'none'",
      "script-src 'self' 'wasm-unsafe-eval'",
      "style-src 'self'",
      "connect-src 'self'",
      worker
        ? "worker-src 'none'"
        : "worker-src 'self'",
      "frame-src 'none'",
      "object-src 'none'",
      "base-uri 'none'",
      "form-action 'none'",
      `frame-ancestors ${appOrigin}`,
    ].join('; '),

    'X-Content-Type-Options': 'nosniff',

    'Referrer-Policy': 'no-referrer',

    'Cross-Origin-Resource-Policy': 'same-origin',

    'Cache-Control': 'no-store',
  }
}


export async function exportRunner({
  appOrigin,
  runnerOrigin,
  outputDir,
  frontendRoot = FRONTEND_ROOT,
}) {
  const validated = resolveRunnerOrigin({
    dev: false,
    configured: runnerOrigin,
    appOrigin,
  })

  if (!validated) {
    throw new Error(
      'Distinct HTTPS application and runner origins required',
    )
  }

  const bridge = await readFile(
    join(frontendRoot, 'python_runner/bridge.js'),
    'utf8',
  )

  if (bridge.split(BRIDGE_ORIGIN).length !== 2) {
    throw new Error('Bridge origin configuration mismatch')
  }

  // 모든 필수 파일을 먼저 검사한다.
  for (const [source] of Object.values(ASSETS)) {
    const info = await stat(join(frontendRoot, source))

    if (!info.isFile() || info.size === 0) {
      throw new Error(`Invalid runtime asset: ${source}`)
    }
  }

  const output = resolve(outputDir)

  // 기존 배포 파일 덮어쓰기 금지.
  await mkdir(output, { recursive: false })

  const assetDir = join(output, 'assets')

  await mkdir(join(assetDir, 'pyodide'), {
    recursive: true,
  })

  for (const [name, [source]] of Object.entries(ASSETS)) {

    const destination = join(assetDir, name)

    if (name === 'bridge.js') {
      await writeFile(
        destination,
        bridge.replace(
          BRIDGE_ORIGIN,
          `const APP_ORIGIN = ${JSON.stringify(appOrigin)}`,
        ),
        'utf8',
      )
    } else {
      await copyFile(
        join(frontendRoot, source),
        destination,
      )
    }
  }

  // 실제 CDN 설정에 적용할 보안 헤더 명세.
  // 이 파일은 assets 디렉터리에 포함하지 않는다.
  const manifest = {
    appOrigin,
    runnerOrigin,
    assets: Object.fromEntries(
      Object.entries(ASSETS).map(
        ([name, [, contentType]]) => [
          name,
          {
            contentType,
            cacheControl: 'no-store',
          },
        ],
      ),
    ),
    defaultHeaders: buildHeaders(appOrigin),
    workerHeaders: buildHeaders(appOrigin, true),
  }

  await writeFile(
    join(output, 'response-headers.json'),
    JSON.stringify(manifest, null, 2) + '\n',
    'utf8',
  )

  return manifest
}


if (
  process.argv[1] &&
  import.meta.url === pathToFileURL(
    resolve(process.argv[1]),
  ).href
) {
  try {
    const { values } = parseArgs({
      options: {
        'app-origin': { type: 'string' },
        'runner-origin': { type: 'string' },
        output: { type: 'string' },
      },
    })

    if (!values.output) {
      throw new Error('Output directory required')
    }

    const manifest = await exportRunner({
      appOrigin: values['app-origin'],
      runnerOrigin: values['runner-origin'],
      outputDir: values.output,
    })

    console.log(
      `PASS: ${Object.keys(manifest.assets).length} runner assets exported`,
    )

    console.log('SUCCESS: Static runner package prepared')

  } catch (error) {
    console.error(error.message)
    process.exitCode = 1
  }
}
