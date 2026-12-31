import { useEffect, useRef, useState } from 'react'
import logo from '../../assets/playmate-auth-logo.png'
import { getAuthUrl } from '../../config/api'

export default function LoginPage({
  onSignup,
}) {
  const loginLock = useRef(false)
  const [isLoggingIn, setIsLoggingIn] = useState(false)
  const [loginError, setLoginError] = useState('')

  useEffect(() => {
    // 브라우저 뒤로 가기 및 페이지 복원 시 잠금 해제
    const resetLogin = () => {
      loginLock.current = false
      setIsLoggingIn(false)
      setLoginError('')
    }

    window.addEventListener('pageshow', resetLogin)

    return () => {
      window.removeEventListener('pageshow', resetLogin)
    }
  }, [])

  const handleDiscordLogin = () => {
    // React 상태 반영 이전의 중복 클릭까지 차단
    if (loginLock.current) return

    loginLock.current = true
    setIsLoggingIn(true)
    setLoginError('')

    try {
      window.location.assign(getAuthUrl('/discord/login'))
    } catch {
      loginLock.current = false
      setIsLoggingIn(false)
      setLoginError('Discord 연결에 실패했습니다. 다시 시도해주세요.')
    }
  }

  return (
    <div className="auth-page">
      <main className="login-main login-main-centered">
        <section className="login-container login-container-centered">
          <div className="login-card">

            <div className="login-card-logo">
              <img
                src={logo}
                alt=""
                aria-hidden="true"
              />
            </div>

            <p className="login-card-description">
              Discord 계정으로 안전하고 간편하게 로그인하세요.
            </p>

            <button
              type="button"
              className="discord-login-button"
              onClick={handleDiscordLogin}
              disabled={isLoggingIn}
              aria-busy={isLoggingIn}
            >
              <span className="discord-icon">◉</span>
              <span>
                {isLoggingIn
                  ? 'Discord 연결 중...'
                  : 'Discord로 간편 로그인'}
              </span>
              <span className="login-arrow">→</span>
            </button>

            {loginError && (
              <p role="alert" className="login-error">
                {loginError}
              </p>
            )}

            <button
              type="button"
              className="signup-text-button"
              onClick={onSignup}
              disabled={isLoggingIn}
            >
              회원가입
            </button>

          </div>
        </section>
      </main>
    </div>
  )
}
