/** 상대방은 항상 같은 익명 프로필로만 표시한다(닉네임·사진 없음). */
export default function AnonymousAvatar({ size = 'md' }) {
  return (
    <span className={`anon-avatar anon-avatar-${size}`} aria-hidden="true">
      <svg viewBox="0 0 24 24" focusable="false">
        <circle cx="12" cy="9" r="4" />
        <path d="M4.5 20.2c1.3-3.6 4.2-5.4 7.5-5.4s6.2 1.8 7.5 5.4" />
      </svg>
    </span>
  )
}
