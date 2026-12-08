/** 익명 프로필 배경 팔레트(파스텔/중간 톤). 흰색 실루엣이 잘 보이는 색만 사용합니다. */
const PALETTE = [
  '#6fa8dc', '#e58fa8', '#8cc7a1', '#f2b36d', '#a58fd6',
  '#5fb8c4', '#e8907a', '#9bb86a', '#d68fc7', '#7f9bd9',
]

/** 문자열 → 0 이상 정수. 서버가 내려준 표시 이름(익명1 등)만 쓰므로 실제 회원 ID는 쓰이지 않습니다. */
function hashString(value) {
  let hash = 0
  for (let i = 0; i < value.length; i += 1) {
    hash = (hash * 31 + value.charCodeAt(i)) >>> 0
  }
  return hash
}

export function anonymousColor(seed) {
  return PALETTE[hashString(String(seed || '익명')) % PALETTE.length]
}

/** 인스타그램/카카오톡 기본 프로필 같은 사람 실루엣 + 사용자별 고정 랜덤 배경색. */
export default function AnonymousAvatar({ seed, color }) {
  return (
    <div className="board-anon-avatar" style={{ background: color || anonymousColor(seed) }} aria-hidden="true">
      <svg viewBox="0 0 36 36" width="100%" height="100%">
        <circle cx="18" cy="13.5" r="7.5"fill="#fff" fillOpacity="0.92" />
        <path d="M6 36c0-7 5.4-12 12-12s12 5 12 12Z" fill="#fff" fillOpacity="0.92" />
      </svg>
    </div>
  )
}
