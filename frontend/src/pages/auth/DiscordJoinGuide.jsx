import { useState } from 'react'
import logo from '../../assets/playmate-auth-logo.png'
import { DISCORD_INVITE_URL } from '../../config/community'

/**
 * 회원가입 직후 한 번만 보여 주는 PlayMate Discord 서버 가입 안내.
 * Discord 인증(OAuth)은 계정 확인일 뿐 서버 가입이 아니므로 그 차이를 알려 준다.
 * 가입하지 않고 넘어가도 웹 서비스는 그대로 이용할 수 있다.
 */
export default function DiscordJoinGuide({ onContinue }) {
  const [opened, setOpened] = useState(false)

  return (
    <div className="auth-page">
      <main className="signup-main">
        <section className="signup-card discord-join-card" aria-labelledby="discord-join-title">
          <div className="signup-logo">
            <img src={logo} alt="" aria-hidden="true" />
          </div>

          <div className="signup-heading">
            <h1 id="discord-join-title">회원가입이 완료되었습니다</h1>
            <p>PlayMate Discord 서버에도 참여하면 모임과 알림을 더 편하게 이용할 수 있습니다.</p>
          </div>

          <div className="discord-join-notice" role="note">
            <strong>Discord 인증과 서버 가입은 서로 다릅니다</strong>
            <p>
              가입할 때 진행한 Discord 인증은 계정 확인만 합니다.
              PlayMate Discord 서버에는 아래 버튼으로 따로 참여해야 합니다.
            </p>
          </div>

          <ul className="discord-join-benefits">
            <li>참여한 모임의 전용 채널에서 함께 대화할 수 있습니다.</li>
            <li>내 글에 달린 댓글 알림을 Discord DM으로 받을 수 있습니다.</li>
            <li>상시 오픈채팅에서 다른 교육생과 정보를 나눌 수 있습니다.</li>
          </ul>

          <div className="discord-join-actions">
            <a
              className="discord-join-button"
              href={DISCORD_INVITE_URL}
              target="_blank"
              rel="noopener noreferrer"
              onClick={() => setOpened(true)}
            >
              Discord 서버 가입하기
            </a>
            <button type="button" className="discord-join-later" onClick={onContinue}>
              {opened ? 'PlayMate 시작하기' : '나중에 가입하기'}
            </button>
          </div>

          <small className="discord-join-footnote">
            {opened
              ? '새 창에서 서버 가입을 마친 뒤 PlayMate를 시작해 주세요.'
              : 'Discord 서버에 가입하지 않아도 PlayMate 웹 서비스는 그대로 이용할 수 있습니다.'}
          </small>
        </section>
      </main>
    </div>
  )
}
