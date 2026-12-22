import { memo } from 'react'

import { tokenizePython } from './pythonTokens'
import styles from './codeShuffle.module.css'

export function Loading({ children = '불러오는 중...' }) {
  return <p role="status" className={styles.muted}>{children}</p>
}

export function ErrorBox({ message, onRetry, retryLabel = '다시 시도' }) {
  return (
    <div className={styles.error} role="alert">
      <span>{message}</span>
      {onRetry && <button type="button" onClick={onRetry}>{retryLabel}</button>}
    </div>
  )
}

export function Heading({ title, children, onBack, backLabel = '게임 메인' }) {
  return (
    <header className={styles.heading}>
      <div>
        <h1>{title}</h1>
        {children && <p>{children}</p>}
      </div>
      {onBack && <button type="button" onClick={onBack}>{backLabel}</button>}
    </header>
  )
}

export function Filter({ label, options, labels, value, onChange }) {
  return (
    <div className={styles.filter} role="group" aria-label={label}>
      {options.map((option) => (
        <button key={option} type="button" aria-pressed={value === option} onClick={() => onChange(option)}>
          {labels[option]}
        </button>
      ))}
    </div>
  )
}

const TOKEN_CLASS = {
  keyword: styles.tokenKeyword,
  string: styles.tokenString,
  number: styles.tokenNumber,
  function: styles.tokenFunction,
  comment: styles.tokenComment,
}

/** Python 문법 강조. 색만 입히고 글자는 그대로 텍스트로 그린다. 끄는 동안 다시 계산하지 않도록 memo로 둔다. */
export const PythonCode = memo(function PythonCode({ code }) {
  return (
    <code>
      {tokenizePython(code).map(({ type, text }, index) => (
        type ? <span key={index} className={TOKEN_CLASS[type]}>{text}</span> : text
      ))}
    </code>
  )
})

export function Code({ children, label, python = false }) {
  return (
    <pre className={styles.code} aria-label={label} tabIndex={0}>
      {python ? <PythonCode code={children} /> : <code>{children}</code>}
    </pre>
  )
}
