import { DISCORD_INVITE_URL } from '../../config/community'

/**
 * 마이페이지의 PlayMate Discord 서버 가입 링크.
 * 회원가입 안내에서 "나중에 가입하기"를 고른 회원도 언제든 가입할 수 있게 한다.
 * 실제 서버 가입 여부는 확인하지 않는다 (가입 여부 API/DB 없음).
 */
export default function MyPageDiscordLink() {
  return (
    <section className="pm-mypage-discord" aria-labelledby="pm-mypage-discord-title">
      <div className="pm-mypage-discord-copy">
        <strong id="pm-mypage-discord-title">PlayMate Discord</strong>
        <small>모임 채널과 댓글 알림은 Discord 서버에서 이용할 수 있어요.</small>
      </div>
      <a
        className="pm-mypage-discord-button"
        href={DISCORD_INVITE_URL}
        target="_blank"
        rel="noopener noreferrer"
      >
        Discord 서버 가입하기
      </a>
    </section>
  )
}
