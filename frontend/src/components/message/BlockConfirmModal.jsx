import { useEffect } from 'react'

/** 받은 쪽지 발신자 차단 확인 모달(#213). open이 false면 렌더링하지 않는다. */
export default function BlockConfirmModal({ open, busy, error, onCancel, onConfirm }) {
  useEffect(() => {
    if (!open) return undefined
    const onKey = (event) => {
      if (event.key === 'Escape' && !busy) onCancel()
    }
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
  }, [open, busy, onCancel])

  if (!open) return null
  return (
    <div className="modal-backdrop" role="presentation" onMouseDown={busy ? undefined : onCancel}>
      <section className="modal block-confirm-modal" role="alertdialog" aria-modal="true"
        aria-labelledby="block-confirm-title" aria-describedby="block-confirm-body"
        onMouseDown={(event) => event.stopPropagation()}>
        <h2 id="block-confirm-title">이 사용자를 차단하시겠습니까?</h2>
        <p id="block-confirm-body" className="block-confirm-body">
          차단하면 해당 사용자와 새로운 쪽지를 주고받을 수 없습니다. 기존에 주고받은 쪽지는 유지되며,
          상대방에게 차단 사실이 직접 전달되지 않습니다.
        </p>
        {error && <p className="message-compose-error" role="alert">{error}</p>}
        <div className="modal-actions">
          <button type="button" className="button ghost" disabled={busy} onClick={onCancel} autoFocus>취소</button>
          <button type="button" className="button danger-solid" disabled={busy} onClick={onConfirm}>
            {busy ? '차단하는 중…' : '차단하기'}
          </button>
        </div>
      </section>
    </div>
  )
}
