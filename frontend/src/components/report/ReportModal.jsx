import { useEffect, useRef, useState } from 'react'
import { reportApi } from '../../services/reportApi'
import { REPORT_DETAIL_MAX_LENGTH, REPORT_REASONS } from '../../utils/reportPolicy'
import { REPORT_TARGET_LABELS, reportErrorText, validateReport } from '../../utils/reports'

/**
 * 게시글·댓글·쪽지 공통 신고 모달(#213). target이 없으면 렌더링하지 않는다. 화면당 하나만 둔다.
 * target: { type: 'POST' | 'COMMENT' | 'MESSAGE', id: number }
 * - 사유를 고르기 전에는 신고 버튼이 비활성이다. 요청 중에는 버튼·입력·닫기를 막는다(ref로 즉시 차단).
 * - 실패하면 입력을 유지하고 안내한다(이미 신고한 대상이면 서버의 중복 안내).
 * - submit을 주지 않으면 공통 신고 API를 호출한다. 게시글은 화면 갱신을 위해 부모가 submit을 넘긴다.
 */
export default function ReportModal({ target, onClose, onReported, submit = reportApi.create }) {
  const [reasonCode, setReasonCode] = useState('')
  const [detail, setDetail] = useState('')
  const [error, setError] = useState('')
  const [sending, setSending] = useState(false)
  const sendingRef = useRef(false)
  const dialogRef = useRef(null)

  useEffect(() => {
    setReasonCode('')
    setDetail('')
    setError('')
    if (target) dialogRef.current?.querySelector('input[type="radio"]')?.focus()
  }, [target])

  useEffect(() => {
    if (!target) return undefined
    const onKey = (event) => {
      if (event.key === 'Escape' && !sendingRef.current) onClose()
    }
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
  }, [target, onClose])

  if (!target) return null

  const label = REPORT_TARGET_LABELS[target.type]
  const invalid = validateReport(reasonCode, detail, REPORT_REASONS, REPORT_DETAIL_MAX_LENGTH)

  async function handleSubmit(event) {
    event.preventDefault()
    if (sendingRef.current) return
    if (invalid) {
      setError(invalid)
      return
    }
    sendingRef.current = true
    setSending(true)
    setError('')
    try {
      const result = await submit({ targetType: target.type, targetId: target.id, reasonCode, detail })
      onReported?.(result, target)
    } catch (submitError) {
      setError(reportErrorText(submitError, target.type))
    } finally {
      sendingRef.current = false
      setSending(false)
    }
  }

  return (
    <div className="modal-backdrop report-modal-backdrop" role="presentation"
      onMouseDown={sending ? undefined : onClose}>
      <section
        ref={dialogRef}
        className="modal report-modal"
        role="dialog"
        aria-modal="true"
        aria-labelledby="report-modal-title"
        onMouseDown={(event) => event.stopPropagation()}
      >
        <button type="button" className="modal-close" disabled={sending} onClick={onClose} aria-label="닫기">×</button>
        <h2 id="report-modal-title">{label} 신고</h2>
        <p className="report-modal-guide">
          신고 내용은 운영자만 확인해요. 신고한 사람의 정보는 상대방에게 공개되지 않아요.
        </p>
        <form onSubmit={handleSubmit}>
          <fieldset className="report-reasons" disabled={sending}>
            <legend>신고 사유 <span className="report-required">(필수)</span></legend>
            {REPORT_REASONS.map((reason) => (
              <label key={reason.code} className={reasonCode === reason.code ? 'is-selected' : ''}>
                <input
                  type="radio"
                  name="report-reason"
                  value={reason.code}
                  checked={reasonCode === reason.code}
                  onChange={() => {
                    setReasonCode(reason.code)
                    if (error) setError('')
                  }}
                />
                {reason.label}
              </label>
            ))}
          </fieldset>
          <label htmlFor="report-detail" className="report-detail-label">상세 사유 (선택)</label>
          <textarea
            id="report-detail"
            rows={4}
            maxLength={REPORT_DETAIL_MAX_LENGTH}
            disabled={sending}
            value={detail}
            placeholder="신고 사유를 자세히 적어주시면 검토에 도움이 돼요."
            onChange={(event) => {
              setDetail(event.target.value)
              if (error) setError('')
            }}
          />
          <div className="report-detail-count" aria-live="polite">
            {detail.length.toLocaleString()} / {REPORT_DETAIL_MAX_LENGTH.toLocaleString()}
          </div>
          {error && <p className="message-compose-error" role="alert">{error}</p>}
          <div className="modal-actions">
            <button type="button" className="button ghost" disabled={sending} onClick={onClose}>취소</button>
            <button type="submit" className="button purple" disabled={sending || Boolean(invalid)}>
              {sending ? '신고하는 중…' : '신고하기'}
            </button>
          </div>
        </form>
      </section>
    </div>
  )
}
