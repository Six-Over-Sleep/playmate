// Tab 자동 완성: 첫 단어는 지원 명령어, 이후 단어는 현재 가상 파일 시스템(snapshot)의 경로로 완성한다.
const HOME = '/home/player'

export function normalizePath(path, cwd) {
  let raw = path
  if (raw === '~' || raw.startsWith('~/')) raw = HOME + raw.slice(1)
  const parts = (raw.startsWith('/') ? raw : `${cwd}/${raw}`).split('/')
  const out = []
  for (const part of parts) {
    if (!part || part === '.') continue
    if (part === '..') out.pop()
    else out.push(part)
  }
  return `/${out.join('/')}`
}

function escapeName(name) {
  return name.replace(/([\s'"\\|&;<>()$`*?[\]#])/g, '\\$1')
}

function unescapeWord(word) {
  return word.replace(/^['"]/, '').replace(/\\(.)/g, '$1')
}

function commonPrefix(values) {
  if (!values.length) return ''
  let prefix = values[0]
  for (const value of values.slice(1)) {
    let i = 0
    while (i < prefix.length && i < value.length && prefix[i] === value[i]) i += 1
    prefix = prefix.slice(0, i)
  }
  return prefix
}

/** 커서 앞까지의 마지막 단어 시작 위치(공백·연산자 기준, 백슬래시 이스케이프 고려). */
function lastWordStart(text) {
  let start = 0
  let i = 0
  let quote = null
  while (i < text.length) {
    const ch = text[i]
    if (ch === '\\' && quote !== "'") {
      i += 2
      continue
    }
    if (quote) {
      if (ch === quote) quote = null
    } else if (ch === '"' || ch === "'") quote = ch
    else if (/[\s|;&<>]/.test(ch)) start = i + 1
    i += 1
  }
  return start
}

function isCommandPosition(before) {
  const trimmed = before.replace(/\s+$/, '')
  return trimmed === '' || /(\|\||&&|[|;])$/.test(trimmed)
}

/**
 * @returns {{ text: string, options: string[] }} 완성된 입력과 (여러 후보일 때) 후보 목록
 */
export function complete(input, { commands = [], files = [], cwd = HOME } = {}) {
  const start = lastWordStart(input)
  const before = input.slice(0, start)
  const word = input.slice(start)
  if (isCommandPosition(before) && !word.includes('/')) {
    const matches = [...new Set(commands)].filter((c) => c.startsWith(word)).sort()
    if (matches.length === 1) return { text: `${before}${matches[0]} `, options: [] }
    const prefix = commonPrefix(matches)
    return { text: before + (prefix.length > word.length ? prefix : word), options: matches.length > 1 ? matches : [] }
  }
  const plain = unescapeWord(word)
  const slash = plain.lastIndexOf('/')
  const dirPart = slash >= 0 ? plain.slice(0, slash + 1) : ''
  const namePart = slash >= 0 ? plain.slice(slash + 1) : plain
  const dir = dirPart ? normalizePath(dirPart, cwd) : cwd
  const base = dir === '/' ? '/' : `${dir}/`
  const entries = files.filter((f) => f.path.startsWith(base) && !f.path.slice(base.length).includes('/')
    && f.path.length > base.length)
  const matches = entries
    .filter((f) => f.name.startsWith(namePart) && (namePart.startsWith('.') || !f.name.startsWith('.')))
    .sort((a, b) => a.name.localeCompare(b.name))
  if (!matches.length) return { text: input, options: [] }
  const escapedDir = dirPart.replace(/([\s'"\\])/g, '\\$1')
  if (matches.length === 1) {
    const only = matches[0]
    const suffix = only.type === 'dir' ? '/' : ' '
    return { text: `${before}${escapedDir}${escapeName(only.name)}${suffix}`, options: [] }
  }
  const prefix = commonPrefix(matches.map((m) => m.name))
  return {
    text: prefix.length > namePart.length ? `${before}${escapedDir}${escapeName(prefix)}` : input,
    options: matches.map((m) => (m.type === 'dir' ? `${m.name}/` : m.name)),
  }
}
