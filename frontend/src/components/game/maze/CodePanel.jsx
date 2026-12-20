import { forwardRef } from 'react'

import bank from './bank'
import { DIRECTIONS, tokenize } from './codeRunner'
import styles from './code-runner.module.css'

// 빈칸 폭은 가장 긴 후보 답 길이에 맞춘다(커서 자리 1칸 포함).
const BLANK_WIDTH = `${Math.max(...Object.values(bank.candidates).flat().map(c => c.length)) + 1}ch`

const TOKEN_CLASS = {
  keyword: styles.tKeyword,
  string: styles.tString,
  number: styles.tNumber,
  function: styles.tFunction,
}

/** 문제 코드. 빈칸(▢)은 입력칸이 되고, 마지막 줄에 구간 방향으로 go(...) 를 붙인다. */
const CodePanel = forwardRef(function CodePanel({ problem, direction, value, onChange, onSubmit, disabled }, inputRef) {
  const lines = [...problem.lines, '', `go("${direction}", steps)`]
  return (
    <pre className={styles.code} aria-label={`${DIRECTIONS[direction].label} 이동하는 코드`}>
      {lines.map((line, i) => (
        <span key={i} className={styles.codeLine}>
          {tokenize(line).map((token, j) => (token.type === 'blank' ? (
            <input
              key={j}
              ref={inputRef}
              className={styles.blank}
              style={{ width: BLANK_WIDTH }}
              aria-label="빈칸"
              autoComplete="off"
              autoCapitalize="off"
              spellCheck={false}
              value={value}
              disabled={disabled}
              onChange={e => onChange(e.target.value)}
              onKeyDown={e => { if (e.key === 'Enter') onSubmit() }}
            />
          ) : (
            <span key={j} className={TOKEN_CLASS[token.type]}>{token.text}</span>
          )))}
          {'\n'}
        </span>
      ))}
    </pre>
  )
})

export default CodePanel
