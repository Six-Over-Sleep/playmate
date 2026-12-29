import { useId, useLayoutEffect, useRef, useState } from 'react'
import { codeShuffleApi } from './codeShuffleApi'
import { createHints } from './hints'
import styles from './codeShuffle.module.css'

export default function HintPanel({ runId, guide, blocked, controller, onSession, compactClock }) {
  const id = useId()
  const toggleButton = useRef(null)
  const [panel, setPanel] = useState(null)
  const [hints] = useState(() => createHints({
    runId, controller, load: codeShuffleApi.hint, onSession, update: setPanel,
  }))

  useLayoutEffect(() => {
    if (blocked) hints.close()
  }, [blocked, hints])

  useLayoutEffect(() => {
    const reset = () => hints.close(true)
    // 다른 탭에서 계정이 바뀌면 이전 경기의 응답과 캐시를 재사용할 수 없다.
    const onVisibility = () => {
      if (!guide && document.hidden) reset()
    }
    document.addEventListener('visibilitychange', onVisibility)
    // 나란히 열린 두 창의 전환은 문서가 계속 visible이어도 blur를 발생시킨다.
    if (!guide) window.addEventListener('blur', reset)
    window.addEventListener('pagehide', reset)
    window.addEventListener('popstate', reset)
    return () => {
      hints.cancel()
      document.removeEventListener('visibilitychange', onVisibility)
      if (!guide) window.removeEventListener('blur', reset)
      window.removeEventListener('pagehide', reset)
      window.removeEventListener('popstate', reset)
    }
  }, [guide, hints])

  function toggle() {
    if (panel) hints.close()
    else if (guide) setPanel({})
    else void hints.show(1)
  }

  const open = Boolean(panel && !blocked)
  const count = panel?.texts?.length ?? 0
  return (
    <div className={styles.hint}>
      <button ref={toggleButton} type="button" aria-expanded={open} aria-controls={id} disabled={blocked} onClick={toggle}>
        <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" aria-hidden="true">
          <path d="M9 17c0-4-4-4-4-9a7 7 0 0 1 14 0c0 5-4 5-4 9zM9 20h6m-5 3h4" />
        </svg>
        {guide ? '기본 풀이 가이드' : open ? '문제별 힌트' : '1단계 힌트 보기'}
        {open && compactClock}
        <span aria-hidden="true">{open ? '⌃' : '⌄'}</span>
      </button>
      <div id={id} hidden={!open}>
        {open && (guide ? (
          <p>Python은 기본적으로 위에서 아래로 실행돼요. 변수를 쓰기 전에 값이 준비되는지, 들여쓰기가 조건문·반복문·함수의 범위와 맞는지 확인해 보세요.</p>
        ) : (
          <>
            <div role="status" aria-live="polite">
              {panel.texts.map((text, i) => (
                <p key={i}><strong>{i ? '2단계 · 풀이 방향' : '1단계 · 개념 이해'}</strong>{text}</p>
              ))}
              {panel.loading && <p>{panel.loading}단계 힌트를 불러오는 중…</p>}
              {panel.message && <p>{panel.message}</p>}
            </div>
            {!panel.loading && (panel.retry || (!panel.message && count === 1)) && (
              <button type="button" onClick={() => {
                toggleButton.current.focus({ preventScroll: true })
                void hints.show(count + 1)
              }}>
                {panel.retry ? '다시 시도' : '2단계 풀이 방향 보기'}
              </button>
            )}
          </>
        ))}
      </div>
    </div>
  )
}
