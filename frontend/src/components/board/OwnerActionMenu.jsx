import { useEffect, useRef, useState } from 'react'

/**
 * 게시글·댓글 작성자용 더보기(⋮) 메뉴. 수정/삭제 핸들러는 부모가 넘긴 것을 그대로 호출한다.
 * 삭제 확인 창은 useBoard의 deletePost·deleteComment가 이미 띄우므로 여기서는 중복해서 띄우지 않는다.
 */
export default function OwnerActionMenu({ disabled, onEdit, onDelete }) {
  const [open, setOpen] = useState(false)
  const rootRef = useRef(null)

  useEffect(() => {
    if (!open) return undefined
    const onPointerDown = (event) => {
      if (rootRef.current && !rootRef.current.contains(event.target)) setOpen(false)
    }
    const onKeyDown = (event) => {
      if (event.key === 'Escape') setOpen(false)
    }
    document.addEventListener('mousedown', onPointerDown)
    document.addEventListener('keydown', onKeyDown)
    return () => {
      document.removeEventListener('mousedown', onPointerDown)
      document.removeEventListener('keydown', onKeyDown)
    }
  }, [open])

  function handleEdit() {
    setOpen(false)
    onEdit()
  }

  function handleDelete() {
    setOpen(false)
    onDelete()
  }

  return (
    <div className="board-owner-menu" ref={rootRef}>
      <button
        type="button"
        className="board-owner-menu-trigger"
        aria-label="더보기"
        aria-haspopup="menu"
        aria-expanded={open}
        disabled={disabled}
        onClick={() => setOpen((value) => !value)}
      >
        <svg width="20" height="20" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true">
          <circle cx="12" cy="5" r="1.8" />
          <circle cx="12" cy="12" r="1.8" />
          <circle cx="12" cy="19" r="1.8" />
        </svg>
      </button>
      {open && (
        <div className="board-owner-menu-list" role="menu">
          <button type="button" role="menuitem" onClick={handleEdit}>수정</button>
          <button type="button" role="menuitem" className="danger" onClick={handleDelete}>삭제</button>
        </div>
      )}
    </div>
  )
}
