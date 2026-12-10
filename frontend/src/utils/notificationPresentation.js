// Only internal board routes are constructed from server-owned safe integer IDs.
const validId = value => Number.isSafeInteger(value) && value > 0
export function notificationPath(item) {
  if (!validId(item?.board_id) || !validId(item?.post_id)) return null
  const path = `/board/${item.board_id}/posts/${item.post_id}`
  if (item.comment_id == null) return path
  return validId(item.comment_id) ? `${path}#comment-${item.comment_id}` : null
}
export function notificationBadge(count) {
  return Number.isSafeInteger(count) && count > 0 ? (count > 99 ? '99+' : String(count)) : ''
}
export function notificationTime(value, now = Date.now()) {
  if (typeof value !== 'string' || !value) return ''
  const timestamp = Date.parse(value)
  if (!Number.isFinite(timestamp)) return ''
  const minutes = Math.max(0, Math.floor((now - timestamp) / 60000))
  if (minutes < 1) return '방금 전'
  if (minutes < 60) return `${minutes}분 전`
  if (minutes < 1440) return `${Math.floor(minutes / 60)}시간 전`
  if (minutes < 10080) return `${Math.floor(minutes / 1440)}일 전`
  return new Intl.DateTimeFormat('ko-KR', { dateStyle: 'medium', timeZone: 'Asia/Seoul' }).format(timestamp)
}
