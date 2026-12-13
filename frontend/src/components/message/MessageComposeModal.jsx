import { useEffect, useRef, useState } from 'react'
import { messageApi } from '../../services/messageApi'
import { MESSAGE_BODY_MAX_LENGTH } from '../../utils/messagePolicy'
import { createClientMessageId, messageErrorText, validateMessageBody } from '../../utils/messages'

/**
 * 익명 쪽지 작성 모달. target이 없으면 렌더링하지 않는다.
 * target: { sourceType: 'POST' | 'COMMENT', sourceId: number }
 * - 발송 중에는 버튼·입력·닫기를 막아 중복 발송을 방지한다(ref로 즉시 차단).
 * - 실패하면 입력 내용과 클라이언트 키를 유지한다. 같은 키로 재시도하면 서버가 한 번만 저장한다.
 * - 성공하면 같은 창에서 완료 안내와 '대화방으로 이동' 버튼을 보여준다(서버가 찾거나 만든 대화방).
 */
export default function MessageComposeModal({ target, onClose, onOpenConversation }) {
  const [body, setBody] = useState('')
  const [error, setError] = useState('')
  const [sending, setSending] = useState(false)
  const [sent, setSent] = useState(null)
  const sendingRef = useRef(false)
  const clientIdRef = useRef(null)
  const textareaRef = useRef(null)

  // 대상이 바뀌면 이전 초안·오류를 남기지 않는다.
  useEffect(() => {
    setBody('')
    setError('')
    setSent(null)
    clientIdRef.current = null
    if (target) textareaRef.current?.focus()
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

  const length = body.length
  const invalid = validateMessageBody(body, MESSAGE_BODY_MAX_LENGTH)

  async function submit(event) {
    event.preventDefault()
    if (sendingRef.current) return
    const problem = validateMessageBody(body, MESSAGE_BODY_MAX_LENGTH)
    if (problem) {
      setError(problem)
      return
    }
    sendingRef.current = true
    setSending(true)
    setError('')
    clientIdRef.current ||= createClientMessageId()
    try {
      const result = await messageApi.send({
        sourceType: target.sourceType,
        sourceId: target.sourceId,
        body: body.trim(),
        clientMessageId: clientIdRef.current,
      })
      clientIdRef.current = null
      setBody('')
      setSent(result)
    } catch (sendError) {
      setError(messageErrorText(sendError))
    } finally {
      sendingRef.current = false
      setSending(false)
    }
  }

  return (
    <div className="modal-backdrop message-compose-backdrop" role="presentation"
      onMouseDown={sending ? undefined : onClose}>
      <section
        className="modal message-compose-modal"
        role="dialog"
        aria-modal="true"
        aria-labelledby="message-compose-title"
        onMouseDown={(event) => event.stopPropagation()}
      >
        <button type="button" className="modal-close" disabled={sending} onClick={onClose} aria-label="닫기">
          ×
        </button>
        <h2 id="message-compose-title">쪽지 보내기</h2>
        <p className="message-compose-recipient">
          받는 사람 <strong>익명</strong>
        </p>
        {sent ? (
          <div className="message-compose-sent" role="status">
            <p>익명 쪽지를 보냈어요. 답장은 쪽지 대화방에서 이어서 주고받을 수 있어요.</p>
            <div className="modal-actions">
              <button type="button" className="button ghost" onClick={onClose}>닫기</button>
              <button type="button" className="button purple" autoFocus
                onClick={() => onOpenConversation?.(sent.conversation_id)}>
                대화방으로 이동
              </button>
            </div>
          </div>
        ) : (
        <form onSubmit={submit}>
          <label htmlFor="message-compose-body" className="sr-only">쪽지 내용</label>
          <textarea
            id="message-compose-body"
            ref={textareaRef}
            rows={6}
            maxLength={MESSAGE_BODY_MAX_LENGTH}
            disabled={sending}
            value={body}
            placeholder="전하고 싶은 내용을 입력해주세요."
            onChange={(event) => {
              setBody(event.target.value)
              if (error) setError('')
            }}
          />
          <div className="message-compose-meta">
            <small>🔒 보내는 사람과 받는 사람 모두 익명으로 표시돼요. 상대방의 닉네임이나 계정 정보는 공개되지 않아요.</small>
            <span className={length > MESSAGE_BODY_MAX_LENGTH ? 'is-over' : ''} aria-live="polite">
              {length.toLocaleString()} / {MESSAGE_BODY_MAX_LENGTH.toLocaleString()}
            </span>
          </div>
          {error && <p className="message-compose-error" role="alert">{error}</p>}
          <div className="modal-actions">
            <button type="button" className="button ghost" disabled={sending} onClick={onClose}>취소</button>
            <button type="submit" className="button purple" disabled={sending || Boolean(invalid)}>
              {sending ? '보내는 중…' : '보내기'}
            </button>
          </div>
        </form>
        )}
      </section>
    </div>
  )
}
