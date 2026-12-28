import { fileURLToPath } from 'node:url'
import { defineConfig, loadEnv, normalizePath } from 'vite'
import react from '@vitejs/plugin-react'

// 프로젝트 루트의 환경변수 사용
const envDir = fileURLToPath(
  new URL('../', import.meta.url),
)

// 보안 패치된 DOMPurify ESM 모듈
// Windows 경로 구분자를 Vite 형식으로 정규화
const patchedDOMPurify = normalizePath(
  fileURLToPath(import.meta.resolve('dompurify')),
)

export default defineConfig(({ mode, command }) => {
  const env = loadEnv(mode, envDir, '')

  const target = (
    env.BACKEND_PROXY_TARGET || ''
  ).trim()

  const previewTarget =
    env.INSIGHTS_PREVIEW === '1'
      ? 'http://127.0.0.1:8000'
      : ''

  const proxyTarget = target || previewTarget

  const liveBattle =
    command === 'serve' &&
    env.VITE_CODING_BATTLE_LIVE === '1'

  if (liveBattle) {
    const localTarget = new URL(proxyTarget)

    if (
      !['localhost', '127.0.0.1'].includes(localTarget.hostname) ||
      (env.VITE_BACKEND_ORIGIN || '').trim()
    ) {
      throw new Error(
        '실제 매칭 개발 모드는 로컬 백엔드 프록시만 사용해야 합니다.',
      )
    }
  }

  // 개발 환경의 백엔드 주소 검증
  if (command === 'serve' && !proxyTarget) {
    throw new Error(
      '프로젝트 루트 .env에 BACKEND_PROXY_TARGET을 설정해 주세요. .env.example을 참고하세요.',
    )
  }

  return {
    plugins: [react()],

    envDir,

    // Monaco 내부 DOMPurify 3.4.17 대신
    // 보안 패치된 npm DOMPurify 3.5.1 사용
    resolve: {
      alias: [
        {
          find: /^\.\/dompurify\/dompurify\.js$/,
          replacement: patchedDOMPurify,
        },
      ],
    },

    server: {
      // 로컬 환경에서만 개발 서버 접근 허용
      host: '127.0.0.1',
      port: 5173,

      proxy: proxyTarget
        ? {
            ...(liveBattle
              ? {
                  '/api/ws/coding-battle': {
                    target: proxyTarget,
                    changeOrigin: true,
                    ws: true,
                  },
                }
              : {}),
            '/api': {
              target: proxyTarget,
              changeOrigin: true,
            },


            '/auth': {
              target: proxyTarget,
              changeOrigin: true,
            },

            '/uploads': {
              target: proxyTarget,
              changeOrigin: true,
            },
          }
        : undefined,
    },
  }
})