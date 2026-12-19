import { useRef } from 'react'
import Editor from '@monaco-editor/react'

import '../runtime/monacoSetup.js'

import styles from '../battleArena.module.css'

const MAX_CODE_LENGTH = 30000

const EDITOR_OPTIONS = Object.freeze({
  automaticLayout: true,

  // Python 코드 작성 환경
  tabSize: 4,
  indentSize: 4,
  insertSpaces: true,
  detectIndentation: false,
  autoIndent: 'full',
  autoClosingBrackets: 'languageDefined',
  autoClosingQuotes: 'languageDefined',

  // 에디터 기능
  lineNumbers: 'on',
  folding: true,
  bracketPairColorization: {
    enabled: true,
  },
  matchBrackets: 'always',
  wordBasedSuggestions: 'currentDocument',
  quickSuggestions: true,
  suggestOnTriggerCharacters: true,

  // 디자인
  fontSize: 14,
  lineHeight: 24,
  fontFamily: 'Consolas, Monaco, monospace',
  fontLigatures: true,

  minimap: {
    enabled: false,
  },

  scrollBeyondLastLine: false,
  renderLineHighlight: 'line',
  roundedSelection: true,
  wordWrap: 'on',

  padding: {
    top: 16,
    bottom: 16,
  },

  // 불필요한 외부 링크 접근 차단
  links: false,
  hover: {
    enabled: true,
  },

  ariaLabel: 'Python 코드 작성',
})

export default function PythonEditor({
  value,
  onChange,
  readOnly = false,
}) {
  const editorRef = useRef(null)

  function handleMount(editor) {
    editorRef.current = editor
  }

  function handleChange(nextValue) {
    if (readOnly) return
    if (typeof onChange !== 'function') return

    const nextCode = nextValue ?? ''

    // 기존 입력 길이 제한 유지
    if (nextCode.length > MAX_CODE_LENGTH) {
      const limitedCode = nextCode.slice(0, MAX_CODE_LENGTH)

      editorRef.current?.setValue(limitedCode)
      onChange(limitedCode)

      return
    }

    onChange(nextCode)
  }

  return (
    <div className={styles.monacoEditor}>
      <Editor
        height="100%"
        language="python"
        theme="vs-dark"
        value={value ?? ''}
        onChange={handleChange}
        onMount={handleMount}
        options={{
          ...EDITOR_OPTIONS,
          readOnly,
        }}
        loading={
          <div
            className={styles.editorLoading}
            role="status"
          >
            코드 에디터를 불러오는 중입니다...
          </div>
        }
      />
    </div>
  )
}