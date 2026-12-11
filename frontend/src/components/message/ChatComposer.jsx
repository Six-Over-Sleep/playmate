import { useLayoutEffect, useRef, useState } from 'react'
import { MESSAGE_BODY_MAX_LENGTH } from '../../utils/messagePolicy'
import {
  createClientMessageId,
  messageErrorText,
  shouldSubmitOnEnter,
  validateMessageBody,
} from '../../utils/messages'

const MAX_HEIGHT = 132
const COUNTER_FROM = 800

/**
 * 대화방 입력창(이미지 첨부 없음).
 * - Enter 전송, Shift+Enter 줄바꿈, 한글 조합 중 Enter는 전송하지 않는다.
 * - 보내는 중에는 다시 보내지 않는다(ref로 즉시 차단). 입력창은 막지 않아 포커스·모바일 키보드가 유지된다.
 * - 성공하면 보낸 내용만 지운다(보내는 동안 더 입력했다면 남긴다). 실패하면 내용과 재전송 키를 유지한다.
 */
export default function ChatComposer({ onSend }) {
  const [body, setBody] = useState('')
  const [error, setError] = useState('')
  const [sending, setSending] = useState(false)
  const sendingRef = useRef(false)
  const clientIdRef = useRef(null)
  const textareaRef = useRef(null)

  useLayoutEffect(() => {
    const textarea = textareaRef.current
    if (!textarea) return
    // scrollHeight에는 테두리가 빠져 있으므로 더해야 한 줄일 때 스크롤바가 생기지 않는다.
    const border = textarea.offsetHeight - textarea.clientHeight
    textarea.style.height = 'auto'
    const height = textarea.scrollHeight + border
    textarea.style.height = `${Math.min(height, MAX_HEIGHT)}px`
    textarea.style.overflowY = height > MAX_HEIGHT ? 'auto' : 'hidden'
  }, [body])

  const invalid = validateMessageBody(body, MESSAGE_BODY_MAX_LENGTH)

  async function submit() {
    if (sendingRef.current) return
    if (invalid) {
      // 빈 입력은 조용히 무시하고, 글자 수 초과만 안내한다.
      if (body.trim()) setError(invalid)
      return
    }
    const sentText = body
    sendingRef.current = true
    setSending(true)
    setError('')
    clientIdRef.current ||= createClientMessageId()
    try {
      await onSend(sentText.trim(), clientIdRef.current)
      clientIdRef.current = null
      setBody((current) => (current === sentText ? '' : current))
    } catch (sendError) {
      setError(messageErrorText(sendError, '메시지를 보내지 못했습니다. 잠시 후 다시 시도해주세요.'))
    } finally {
      sendingRef.current = false
      setSending(false)
      textareaRef.current?.focus()
    }
  }

  return (
    <form
      className="chat-composer"
      onSubmit={(event) => {
        event.preventDefault()
        submit()
      }}
    >
      {error && <p className="chat-composer-error" role="alert">{error}</p>}
      <div className="chat-composer-row">
        <label htmlFor="chat-composer-input" className="sr-only">메시지 입력</label>
        <textarea
          id="chat-composer-input"
          ref={textareaRef}
          rows={1}
          maxLength={MESSAGE_BODY_MAX_LENGTH}
          value={body}
          placeholder="메시지를 입력하세요."
          enterKeyHint="send"
          onChange={(event) => {
            setBody(event.target.value)
            if (error) setError('')
          }}
          onKeyDown={(event) => {
            if (!shouldSubmitOnEnter(event)) return
            event.preventDefault()
            submit()
          }}
        />
        <button
          type="submit"
          className="chat-send-button"
          disabled={sending || Boolean(invalid)}
          aria-label={sending ? '보내는 중' : '보내기'}
          // 버튼을 눌러도 입력창 포커스(모바일 키보드)를 유지한다.
          onMouseDown={(event) => event.preventDefault()}
        >
          {sending ? <span className="chat-send-spinner" aria-hidden="true" /> : (
            <svg viewBox="0 0 24 24" aria-hidden="true" focusable="false">
              <path d="M4 12 20 4l-4 16-4.5-6.5L4 12Z" />
              <path d="m11.5 13.5 3.5-4" />
            </svg>
          )}
        </button>
      </div>
      {body.length >= COUNTER_FROM && (
        <p className={`chat-composer-count${body.length >= MESSAGE_BODY_MAX_LENGTH ? ' is-full' : ''}`} aria-live="polite">
          {body.length.toLocaleString()} / {MESSAGE_BODY_MAX_LENGTH.toLocaleString()}
        </p>
      )}
    </form>
  )
}
