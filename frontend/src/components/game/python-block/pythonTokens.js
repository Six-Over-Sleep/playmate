// Python 코드를 색으로 구분해 보여주기 위한 표시 전용 토큰화. 코드를 실행하거나 바꾸지 않는다.
// 모든 토큰의 text를 이어 붙이면 항상 원본과 같다. 해석하기 어려운 부분은 type이 null인 일반 텍스트로 둔다.
const words = (text) => new Set(text.split(' '))

const KEYWORDS = words('False None True and as assert async await break class continue def del elif else except finally '
  + 'for from global if import in is lambda nonlocal not or pass raise return try while with yield')
const BUILTINS = words('abs all any bin bool chr dict divmod enumerate filter float format frozenset getattr hasattr hash '
  + 'hex id input int isinstance issubclass iter len list map max min next object oct open ord pow print property range '
  + 'repr reversed round set setattr slice sorted staticmethod classmethod str sum super tuple type vars zip')

const PREFIX = String.raw`(?:[rR][bBfF]?|[bBfF][rR]?|[uU])?`
const PATTERN = new RegExp([
  // 닫히지 않은 여러 줄 문자열은 블록 끝까지 문자열로 본다
  String.raw`(?<string>${PREFIX}(?:"""(?:\\[^]|(?!""")[^])*(?:"""|$)|'''(?:\\[^]|(?!''')[^])*(?:'''|$)|"(?:\\[^]|[^"\\\n])*"|'(?:\\[^]|[^'\\\n])*'))`,
  // 닫히지 않은 한 줄 문자열은 그 줄 끝까지 일반 텍스트로 둔다
  String.raw`(?<broken>["'][^\n]*)`,
  String.raw`(?<comment>#[^\n]*)`,
  String.raw`(?<number>0[xX][\da-fA-F_]+|0[bB][01_]+|0[oO][0-7_]+|(?:\d[\d_]*(?:\.[\d_]*)?|\.\d[\d_]*)(?:[eE][+-]?\d+)?[jJ]?)`,
  String.raw`(?<name>[\p{L}_][\p{L}\p{M}\p{N}_]*)`,
].join('|'), 'gu')

function nameType(name, code, start, end) {
  if (KEYWORDS.has(name)) return 'keyword'
  if (/^[ \t]*\(/.test(code.slice(end, end + 20))) return 'function' // 호출하거나 정의하는 이름
  if (/\bclass[ \t]+$/.test(code.slice(Math.max(0, start - 20), start))) return 'function'
  const isAttribute = code[start - 1] === '.'
  return BUILTINS.has(name) && !isAttribute ? 'function' : null
}

/** 반환: [{ type: 'keyword' | 'string' | 'number' | 'function' | 'comment' | null, text }] */
export function tokenizePython(code) {
  const tokens = []
  const push = (type, text) => {
    if (!text) return
    const last = tokens.at(-1)
    if (type === null && last?.type === null) last.text += text
    else tokens.push({ type, text })
  }

  let position = 0
  for (const match of code.matchAll(PATTERN)) {
    const [text] = match
    const end = match.index + text.length
    push(null, code.slice(position, match.index))
    const { string, comment, number, name } = match.groups
    if (string) push('string', text)
    else if (comment) push('comment', text)
    else if (number) push('number', text)
    else push(name ? nameType(name, code, match.index, end) : null, text)
    position = end
  }
  push(null, code.slice(position))
  return tokens
}
