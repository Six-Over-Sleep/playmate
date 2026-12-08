import { avatarColor } from './avatarColor'

/** 인스타그램/카카오톡 기본 프로필 같은 사람 실루엣 + 작성자별 고정 배경색. 색을 직접 줄 수도 있다. */
export default function DefaultAvatar({ seed, color }) {
  return (
    <div className="board-default-avatar" style={{ background: color || avatarColor(seed) }} aria-hidden="true">
      <svg viewBox="0 0 36 36" width="100%" height="100%">
        <circle cx="18" cy="13.5" r="7.5" fill="#fff" fillOpacity="0.92" />
        <path d="M6 36c0-7 5.4-12 12-12s12 5 12 12Z" fill="#fff" fillOpacity="0.92" />
      </svg>
    </div>
  )
}
