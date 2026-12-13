/**
 * 편집기에 남아 있는 "저장하지 않은 후기 초안"을 판별합니다.
 * - 별점도 내용도 없으면 초안이 아닙니다.
 * - 수정 중인 기존 후기와 별점·내용이 같으면 바뀐 것이 없으므로 초안이 아닙니다.
 * 초안은 화면(부모 상태)에만 보관하며 서버나 브라우저 저장소에 자동 저장하지 않습니다.
 */
export function pendingReviewDraft({ review = null, rating = 0, content = '' }) {
  const text = typeof content === 'string' ? content : ''
  const score = Number.isInteger(rating) ? rating : 0
  if (!text.trim() && !score) return null
  if (review && score === review.rating && text.trim() === review.content) return null
  return { rating: score, content: text }
}
