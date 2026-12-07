import { resolveDiscordInviteUrl } from '../utils/discordInvite.js'

/** 화면에서 쓰는 PlayMate Discord 서버 초대 링크 (공식 링크, 선택적으로 VITE_DISCORD_INVITE_URL). */
export const DISCORD_INVITE_URL = resolveDiscordInviteUrl(import.meta.env.VITE_DISCORD_INVITE_URL)
