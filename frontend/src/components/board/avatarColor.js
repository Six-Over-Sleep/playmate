/** 기본 프로필 배경 팔레트(파스텔/중간 톤). 흰색 실루엣이 잘 보이는 색만 사용한다. */
export const AVATAR_PALETTE = [
  '#6fa8dc', '#e58fa8', '#8cc7a1', '#f2b36d', '#a58fd6',
  '#5fb8c4', '#e8907a', '#9bb86a', '#d68fc7', '#7f9bd9',
]

/** 문자열 → 0 이상 정수. 같은 문자열은 항상 같은 값이다. */
function hashString(value) {
  let hash = 0
  for (let i = 0; i < value.length; i += 1) {
    hash = (hash * 31 + value.charCodeAt(i)) >>> 0
  }
  return hash
}

/** 서버가 내려준 표시 이름(익명1 등)만 쓰므로 실제 회원 ID는 쓰이지 않는다. */
export function avatarColor(seed) {
  return AVATAR_PALETTE[hashString(String(seed || '익명')) % AVATAR_PALETTE.length]
}
