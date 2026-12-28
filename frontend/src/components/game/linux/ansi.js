// ANSI SGR(색상·굵기) 시퀀스를 React 가 텍스트로 렌더링할 조각 목록으로 바꾼다.
// HTML 을 만들지 않으므로 출력에 포함된 <script> 등은 그대로 문자열로만 표시된다.
const SGR = /\x1b\[([0-9;]*)m/g
// eslint-disable-next-line no-control-regex
const OTHER_ESCAPES = /\x1b\[[0-9;?]*[A-Za-z]|\x1b[()][A-Za-z0-9]|[\x00-\x08\x0b\x0c\x0e-\x1a\x1c-\x1f\x7f]/g

function apply(style, codes) {
  const next = { ...style }
  const list = codes === '' ? [0] : codes.split(';').map((v) => Number(v || 0))
  for (const code of list) {
    if (code === 0) {
      next.fg = null
      next.bg = null
      next.bold = false
      next.dim = false
      next.underline = false
    } else if (code === 1) next.bold = true
    else if (code === 2) next.dim = true
    else if (code === 4) next.underline = true
    else if (code === 22) {
      next.bold = false
      next.dim = false
    } else if (code === 24) next.underline = false
    else if ((code >= 30 && code <= 37) || (code >= 90 && code <= 97)) next.fg = code
    else if (code === 39) next.fg = null
    else if ((code >= 40 && code <= 47) || (code >= 100 && code <= 107)) next.bg = code
    else if (code === 49) next.bg = null
  }
  return next
}

export function styleClass(style) {
  const names = []
  if (style.fg) names.push(`ansi-fg-${style.fg}`)
  if (style.bg) names.push(`ansi-bg-${style.bg}`)
  if (style.bold) names.push('ansi-bold')
  if (style.dim) names.push('ansi-dim')
  if (style.underline) names.push('ansi-underline')
  return names.join(' ')
}

/** "\x1b[01;34mdir\x1b[0m" → [{ text: 'dir', className: 'ansi-fg-34 ansi-bold' }] */
export function parseAnsi(input) {
  const text = String(input ?? '')
  const segments = []
  let style = { fg: null, bg: null, bold: false, dim: false, underline: false }
  let last = 0
  const push = (chunk) => {
    const clean = chunk.replace(OTHER_ESCAPES, '')
    if (!clean) return
    const className = styleClass(style)
    const prev = segments[segments.length - 1]
    if (prev && prev.className === className) prev.text += clean
    else segments.push({ text: clean, className })
  }
  SGR.lastIndex = 0
  let match
  while ((match = SGR.exec(text)) !== null) {
    push(text.slice(last, match.index))
    style = apply(style, match[1])
    last = SGR.lastIndex
  }
  push(text.slice(last))
  return segments
}

export function stripAnsi(input) {
  return parseAnsi(input).map((s) => s.text).join('')
}
