import { useEffect, useLayoutEffect, useRef } from 'react'
import { useLocation } from 'react-router-dom'
import { commentTargetId, resolveCommentTarget } from '../utils/notificationCommentTarget.js'

/** Detail renders only after its post and comments have both been loaded. */
export function useNotificationCommentTarget(boardId, postId, comments) {
  const { pathname, hash, key } = useLocation()
  const sectionRef = useRef(null)
  const targetId = commentTargetId(pathname, hash, boardId, postId)
  const targetState = resolveCommentTarget(targetId, comments)

  useLayoutEffect(() => {
    if (targetId !== null) return

    window.scrollTo({
      top: 0,
      left: 0,
      behavior: 'instant',
    })
  }, [key, pathname, hash, targetId])

  useEffect(() => {
    if (targetState === 'none') return undefined
    // A location key also changes when the same notification is selected again.
    const frame = window.requestAnimationFrame(() => {
      const section = sectionRef.current
      if (!section) return
      const article = targetState === 'found'
        ? section.querySelector(`[data-notification-comment-id="${targetId}"]`)
        : null
      const element = article || section
      element.focus({ preventScroll: true })
      element.scrollIntoView({ block: 'start', behavior: 'instant' })
    })
    return () => window.cancelAnimationFrame(frame)
  }, [key, pathname, hash, targetId, targetState])

  return { sectionRef, targetId: targetState === 'found' ? targetId : null, targetMissing: targetState === 'missing' }
}
