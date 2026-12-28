import { memo, useCallback, useEffect, useImperativeHandle, useLayoutEffect, useRef, useState, forwardRef } from 'react'

import { parseAnsi } from './ansi'
import { complete } from './completion'

const MAX_LINES = 1500
const MAX_PASTE_LINES = 10

let lineSeq = 0
export function makeLine(type, text, extra = {}) {
  lineSeq += 1
  return { id: lineSeq, type, text: String(text ?? ''), ...extra }
}

const AnsiText = memo(function AnsiText({ text }) {
  return parseAnsi(text).map((segment, index) => (
    segment.className
      ? <span key={index} className={segment.className}>{segment.text}</span>
      : <span key={index}>{segment.text}</span>
  ))
})

function Prompt({ user = 'player', host = 'playmate', path = '~' }) {
  return (
    <span className="lq-prompt" aria-hidden="true">
      <span className="lq-prompt-user">{user}@{host}</span>
      <span>:</span>
      <span className="lq-prompt-path">{path}</span>
      <span>$ </span>
    </span>
  )
}

/**
 * GNOME Terminal 스타일 터미널 렌더러. 명령을 직접 실행하지 않고 onSubmit 으로 넘기기만 한다.
 * 실제 실행은 서버의 가상 셸 엔진이 담당한다.
 */
const Terminal = forwardRef(function Terminal({
  lines, onLines, prompt, onSubmit, busy, commands, files, disabled, fontSize = 14, onInterrupt,
}, ref) {
  const [value, setValue] = useState('')
  const [caret, setCaret] = useState(0)
  const [history, setHistory] = useState([])
  const [historyIndex, setHistoryIndex] = useState(null)
  const [draft, setDraft] = useState('')
  const inputRef = useRef(null)
  const scrollRef = useRef(null)
  const stickRef = useRef(true)
  const queueRef = useRef([])

  useImperativeHandle(ref, () => ({
    focus: () => inputRef.current?.focus({ preventScroll: true }),
    setHistory: (items) => setHistory(items.slice(-200)),
  }), [])

  const append = useCallback((items) => {
    onLines((prev) => {
      const next = prev.concat(items)
      return next.length > MAX_LINES ? next.slice(next.length - MAX_LINES) : next
    })
  }, [onLines])

  useLayoutEffect(() => {
    const el = scrollRef.current
    if (el && stickRef.current) el.scrollTop = el.scrollHeight
  }, [lines, value])

  const syncCaret = () => {
    const el = inputRef.current
    if (el) setCaret(el.selectionStart ?? el.value.length)
  }

  const run = useCallback(async (text) => {
    append([makeLine('cmd', text, { prompt: { ...prompt } })])
    if (text.trim()) {
      setHistory((prev) => (prev[prev.length - 1] === text ? prev : prev.concat(text).slice(-200)))
    }
    setHistoryIndex(null)
    setDraft('')
    stickRef.current = true
    await onSubmit(text)
  }, [append, onSubmit, prompt])

  // 붙여넣은 여러 줄은 bash 처럼 한 줄씩 순서대로 실행한다.
  useEffect(() => {
    if (busy || disabled || !queueRef.current.length) return
    const next = queueRef.current.shift()
    run(next)
  }, [busy, disabled, run])

  const submit = () => {
    if (busy || disabled) return
    const text = value
    setValue('')
    setCaret(0)
    run(text)
  }

  const setInput = (text) => {
    setValue(text)
    setCaret(text.length)
    requestAnimationFrame(() => {
      const el = inputRef.current
      if (el) el.setSelectionRange(text.length, text.length)
    })
  }

  const onKeyDown = (event) => {
    const key = event.key
    const ctrl = event.ctrlKey || event.metaKey
    if (key === 'Enter') {
      event.preventDefault()
      submit()
    } else if (key === 'ArrowUp') {
      event.preventDefault()
      if (!history.length) return
      const index = historyIndex === null ? history.length - 1 : Math.max(0, historyIndex - 1)
      if (historyIndex === null) setDraft(value)
      setHistoryIndex(index)
      setInput(history[index])
    } else if (key === 'ArrowDown') {
      event.preventDefault()
      if (historyIndex === null) return
      const index = historyIndex + 1
      if (index >= history.length) {
        setHistoryIndex(null)
        setInput(draft)
      } else {
        setHistoryIndex(index)
        setInput(history[index])
      }
    } else if (key === 'Tab') {
      event.preventDefault()
      const head = value.slice(0, caret)
      const tail = value.slice(caret)
      const result = complete(head, { commands, files, cwd: prompt.cwd })
      if (result.options.length) {
        append([makeLine('cmd', value, { prompt: { ...prompt } }), makeLine('out', result.options.join('   ') + '\n')])
      }
      const text = result.text + tail
      setValue(text)
      setCaret(result.text.length)
      requestAnimationFrame(() => inputRef.current?.setSelectionRange(result.text.length, result.text.length))
    } else if (ctrl && (key === 'c' || key === 'C')) {
      const selection = window.getSelection()?.toString()
      const inputSelected = inputRef.current && inputRef.current.selectionStart !== inputRef.current.selectionEnd
      if (selection || inputSelected) return // 선택 영역이 있으면 브라우저 기본 복사
      event.preventDefault()
      queueRef.current = []
      append([makeLine('cmd', `${value}^C`, { prompt: { ...prompt } })])
      setValue('')
      setCaret(0)
      setHistoryIndex(null)
      onInterrupt?.()
    } else if (ctrl && (key === 'l' || key === 'L')) {
      event.preventDefault()
      onLines(() => [])
    } else if (ctrl && (key === 'u' || key === 'U')) {
      event.preventDefault()
      setInput(value.slice(caret))
      requestAnimationFrame(() => inputRef.current?.setSelectionRange(0, 0))
      setCaret(0)
    }
  }

  const onPaste = (event) => {
    const text = event.clipboardData?.getData('text') ?? ''
    if (!/\r?\n/.test(text)) return
    event.preventDefault()
    const parts = text.replace(/\r/g, '').split('\n')
    const first = value.slice(0, caret) + parts[0]
    const rest = parts.slice(1)
    const lastPart = rest.pop() ?? ''
    const runnable = [first, ...rest].slice(0, MAX_PASTE_LINES)
    queueRef.current = runnable.slice(1)
    setInput(lastPart)
    run(runnable[0])
  }

  const onScroll = () => {
    const el = scrollRef.current
    if (!el) return
    stickRef.current = el.scrollHeight - el.scrollTop - el.clientHeight < 24
  }

  const focusInput = () => {
    if (window.getSelection()?.toString()) return
    inputRef.current?.focus({ preventScroll: true })
  }

  const before = value.slice(0, caret)
  const atCaret = value.slice(caret, caret + 1)
  const after = value.slice(caret + 1)

  return (
    <div
      className="lq-terminal"
      style={{ fontSize }}
      onMouseUp={focusInput}
      role="presentation"
    >
      <div
        ref={scrollRef}
        className="lq-terminal-scroll"
        onScroll={onScroll}
        role="log"
        aria-live="polite"
        aria-label="터미널 출력"
      >
        {lines.map((line) => (
          line.type === 'cmd' ? (
            <div key={line.id} className="lq-line lq-line-cmd">
              <Prompt {...line.prompt} />
              <span className="lq-cmd-text">{line.text}</span>
            </div>
          ) : (
            <div key={line.id} className={`lq-line lq-line-${line.type}`}>
              <AnsiText text={line.text} />
            </div>
          )
        ))}
        <div className={`lq-line lq-input-line${busy ? ' is-busy' : ''}`}>
          {!busy && <Prompt {...prompt} />}
          <span className="lq-input-wrap">
            <span className="lq-input-mirror" aria-hidden="true">
              {before}
              <span className="lq-cursor">{atCaret || ' '}</span>
              {after}
            </span>
            <input
              ref={inputRef}
              className="lq-input"
              value={value}
              onChange={(event) => {
                setValue(event.target.value)
                setCaret(event.target.selectionStart ?? event.target.value.length)
              }}
              onKeyDown={onKeyDown}
              onKeyUp={syncCaret}
              onSelect={syncCaret}
              onClick={syncCaret}
              onPaste={onPaste}
              maxLength={1000}
              autoComplete="off"
              autoCorrect="off"
              autoCapitalize="off"
              spellCheck={false}
              enterKeyHint="go"
              aria-label={`명령어 입력, 현재 경로 ${prompt.path}`}
              disabled={disabled}
            />
          </span>
        </div>
      </div>
    </div>
  )
})

export default Terminal
