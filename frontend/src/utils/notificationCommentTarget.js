// Resolve only a positive, safe-integer comment fragment belonging to the rendered post.
export function commentTargetId(pathname, hash, boardId, postId) {
  if (![boardId, postId].every(id => Number.isSafeInteger(id) && id > 0)) return null
  if (pathname !== `/board/${boardId}/posts/${postId}`) return null
  const match = /^#comment-([1-9][0-9]*)$/.exec(hash)
  if (!match) return null
  const id = Number(match[1])
  return Number.isSafeInteger(id) ? id : null
}

export function resolveCommentTarget(id, comments) {
  if (!Number.isSafeInteger(id) || id <= 0) return 'none'
  const comment = comments.find(row => row.id === id)
  return comment && !comment.is_deleted ? 'found' : 'missing'
}

// Notification navigation deliberately reloads even when only the hash/history key changes.
export function isNotificationPostNavigation(location, route) {
  if (!route || ![route.boardId, route.postId].every(id => Number.isSafeInteger(id) && id > 0)) return false
  if (location.pathname !== `/board/${route.boardId}/posts/${route.postId}`) return false
  return location.state?.notificationTarget === true || commentTargetId(location.pathname, location.hash, route.boardId, route.postId) !== null
}

export function notificationRouteDecision(location, route, handledPath, handledKey, busy) {
  const notification = isNotificationPostNavigation(location, route)
  if (notification && busy) return { reload: false, key: handledKey }
  return {
    reload: handledPath !== location.pathname || (notification && handledKey !== location.key),
    key: notification ? location.key : null,
  }
}
