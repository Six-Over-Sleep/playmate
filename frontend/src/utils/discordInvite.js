/**
 * PlayMate 공식 Discord 서버 초대 링크.
 *
 * 초대 링크는 이 파일에서만 정의한다 (컴포넌트에 직접 적지 않는다).
 * 운영에서 링크를 바꿔야 하면 VITE_DISCORD_INVITE_URL로 덮어쓸 수 있으며,
 * Discord 초대 주소 형식이 아니면 무시하고 공식 링크를 쓴다.
 */
export const OFFICIAL_DISCORD_INVITE_URL = 'https://discord.gg/c9ahBdEvr'

function isDiscordInvite(url) {
  if (url.protocol !== 'https:' || url.username || url.password || url.port) return false
  if (url.hostname === 'discord.gg') return /^\/[A-Za-z0-9-]+$/.test(url.pathname)
  if (url.hostname === 'discord.com') return /^\/invite\/[A-Za-z0-9-]+$/.test(url.pathname)
  return false
}

/** 설정값이 올바른 Discord 초대 주소면 그대로, 아니면 공식 링크를 돌려준다. */
export function resolveDiscordInviteUrl(value) {
  const raw = typeof value === 'string' ? value.trim() : ''
  if (!raw) return OFFICIAL_DISCORD_INVITE_URL
  try {
    const url = new URL(raw)
    return isDiscordInvite(url) ? url.toString() : OFFICIAL_DISCORD_INVITE_URL
  } catch {
    return OFFICIAL_DISCORD_INVITE_URL
  }
}
