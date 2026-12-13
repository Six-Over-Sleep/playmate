import { memo } from 'react'

/**
 * 게시글·댓글 작성자 영역 오른쪽의 '쪽지'·'신고' 텍스트 버튼(#213). 게시글과 댓글이 함께 쓴다.
 * - 표시 조건은 부모가 서버 응답(is_owner·is_deleted 등)으로 계산해 넘긴다. 실제 허용 여부는 서버가 다시 검사한다.
 * - 버튼을 누를 때만 부모의 모달을 연다. 렌더링 자체는 API를 호출하지 않는다.
 * - 작성자 ID 등 식별 정보를 받지도, DOM에 남기지도 않는다.
 */
function AuthorActions({ targetLabel, canMessage, canReport, onMessage, onReport, disabled = false }) {
  if (!canMessage && !canReport) return null
  return (
    <div className="author-actions" role="group" aria-label={`${targetLabel} 작성자 메뉴`}>
      {canMessage && (
        <button type="button" className="author-action" disabled={disabled} onClick={onMessage}
          aria-label={`${targetLabel} 작성자에게 익명 쪽지 보내기`}>
          쪽지
        </button>
      )}
      {canReport && (
        <button type="button" className="author-action" disabled={disabled} onClick={onReport}
          aria-label={`${targetLabel} 신고`}>
          신고
        </button>
      )}
    </div>
  )
}

export default memo(AuthorActions)
