import { useEffect, useLayoutEffect, useRef, useState } from 'react'

import { dropIndex, indentedCode } from './blockOrder'
import { PythonCode } from './ui'
import styles from './codeShuffle.module.css'

const DRAG_THRESHOLD = 4 // 단순 클릭을 끌기로 오인하지 않을 최소 이동(px)
// 끌던 블록이 이 범위(px)에 닿으면 자동으로 스크롤한다. 위쪽은 고정 헤더와 상태 줄, 아래쪽은 제출 영역 높이를 포함한다.
const SCROLL_EDGE = { top: 150, bottom: 120 }
const SCROLL_SPEED = 9

const KEY_TARGETS = {
  ArrowUp: (index) => index - 1,
  ArrowDown: (index) => index + 1,
  Home: () => 0,
  End: (_, last) => last,
}

/** 코드가 길어 생긴 가로 스크롤 막대를 누른 것인지 확인한다. */
const onScrollbar = (event) => {
  const pre = event.target.closest('pre')
  return Boolean(pre) && event.clientY > pre.getBoundingClientRect().top + pre.clientTop + pre.clientHeight
}

/**
 * 순서를 바꿀 수 있는 코드 블록 목록.
 * - 마우스: 블록 아무 곳이나 끌기 / 터치: 왼쪽 손잡이 끌기(나머지 영역은 화면 스크롤)
 * - 위·아래 버튼 / 손잡이에 포커스를 두고 방향키·Home·End
 * - 끄는 동안에는 놓일 위치만 표시하고, 놓았을 때 onMove를 한 번 호출한다. 순서의 원본은 항상 order 하나다.
 */
export default function BlockList({ blocks, order, disabled, onMove }) {
  const list = useRef(null)
  const refocus = useRef(null)
  const stopDrag = useRef(null)
  const [drag, setDrag] = useState(null) // { id, from, to, offset }
  const [announcement, setAnnouncement] = useState('')
  const byId = new Map(blocks.map((block) => [block.id, block]))

  const move = (from, to, control) => {
    const target = Math.min(order.length - 1, Math.max(0, to))
    if (disabled || !onMove(from, target)) return
    refocus.current = control ? { id: order[from], control } : null
    setAnnouncement(`${from + 1}번째 블록을 ${target + 1}번째로 옮겼어요.`)
  }

  // DOM 순서가 바뀌면 포커스가 사라질 수 있으므로 같은 블록의 같은 버튼으로 돌려준다
  useLayoutEffect(() => {
    if (!refocus.current) return
    const { id, control } = refocus.current
    refocus.current = null
    const item = list.current?.querySelector(`[data-block="${CSS.escape(id)}"]`)
    const button = item?.querySelector(`[data-control="${control}"]`)
    const target = button && !button.disabled ? button : item?.querySelector('[data-control="handle"]')
    target?.focus()
  }, [order])

  // 제출·시간 종료로 잠기거나 화면을 떠나면 끌던 동작을 취소한다
  useEffect(() => { if (disabled) stopDrag.current?.() }, [disabled])
  useEffect(() => () => stopDrag.current?.(), [])

  const beginDrag = (event, index) => {
    if (disabled || stopDrag.current || event.button !== 0 || !event.isPrimary || onScrollbar(event)) return
    const control = event.target.closest('[data-control]')?.dataset.control
    if (control && control !== 'handle') return
    if (event.pointerType !== 'mouse' && control !== 'handle') return

    const id = order[index]
    const { pointerId } = event
    const startY = event.clientY + window.scrollY
    let clientY = event.clientY
    let active = false
    let target = index
    let frame = 0

    const update = () => {
      const centers = [...list.current.querySelectorAll('[data-block]')]
        .filter((item) => item.dataset.block !== id)
        .map((item) => {
          const box = item.getBoundingClientRect()
          return box.top + box.height / 2
        })
      target = dropIndex(centers, clientY)
      setDrag({ id, from: index, to: target, offset: clientY + window.scrollY - startY })
    }
    const autoScroll = () => {
      let step = 0
      if (clientY < SCROLL_EDGE.top) step = -SCROLL_SPEED
      else if (clientY > window.innerHeight - SCROLL_EDGE.bottom) step = SCROLL_SPEED
      if (step) {
        window.scrollBy(0, step)
        update()
      }
      frame = requestAnimationFrame(autoScroll)
    }
    const onPointerMove = (next) => {
      if (next.pointerId !== pointerId) return
      clientY = next.clientY
      if (!active) {
        if (Math.abs(clientY + window.scrollY - startY) < DRAG_THRESHOLD) return
        active = true
        frame = requestAnimationFrame(autoScroll)
      }
      update()
    }
    const stop = () => {
      cancelAnimationFrame(frame)
      window.removeEventListener('pointermove', onPointerMove)
      window.removeEventListener('pointerup', onPointerUp)
      window.removeEventListener('pointercancel', onPointerCancel)
      window.removeEventListener('keydown', onKeyDown)
      stopDrag.current = null
      setDrag(null)
    }
    const onPointerUp = (next) => {
      if (next.pointerId !== pointerId) return
      stop()
      if (active) move(index, target)
    }
    const onPointerCancel = (next) => { if (next.pointerId === pointerId) stop() }
    const onKeyDown = (next) => { if (next.key === 'Escape') stop() }

    window.addEventListener('pointermove', onPointerMove)
    window.addEventListener('pointerup', onPointerUp)
    window.addEventListener('pointercancel', onPointerCancel)
    window.addEventListener('keydown', onKeyDown)
    stopDrag.current = stop
  }

  const onHandleKeyDown = (event, index) => {
    const targetOf = KEY_TARGETS[event.key]
    if (!targetOf || event.altKey || event.ctrlKey || event.metaKey) return
    event.preventDefault()
    move(index, targetOf(index, order.length - 1), 'handle')
  }

  const blockClass = (id, index) => [
    styles.block,
    drag?.id === id && styles.dragging,
    drag && drag.to !== drag.from && index === drag.to
      && (drag.to < drag.from ? styles.dropBefore : styles.dropAfter),
  ].filter(Boolean).join(' ')

  return (
    <div className={styles.blocks}>
      <p className={styles.help} id="code-shuffle-help">
        <strong>블록 {order.length}개</strong> 손잡이 끌기 · 방향키 또는 ▲▼
      </p>
      <ol ref={list} aria-label="코드 블록" aria-describedby="code-shuffle-help">
        {order.map((id, index) => (
          <li
            key={id}
            data-block={id}
            className={blockClass(id, index)}
            style={drag?.id === id ? { transform: `translateY(${drag.offset}px)` } : undefined}
            onPointerDown={(event) => beginDrag(event, index)}
          >
            <button
              type="button"
              data-control="handle"
              className={styles.handle}
              disabled={disabled}
              aria-label={`${index + 1}번째 블록, 방향키로 이동`}
              onKeyDown={(event) => onHandleKeyDown(event, index)}
            >
              <span aria-hidden="true">⠿</span>
              <span aria-hidden="true">{index + 1}</span>
            </button>
            <pre><PythonCode code={indentedCode(byId.get(id))} /></pre>
            <span className={styles.arrows}>
              <button
                type="button"
                data-control="up"
                disabled={disabled || index === 0}
                aria-label={`${index + 1}번째 블록 위로 이동`}
                onClick={() => move(index, index - 1, 'up')}
              >
                ▲
              </button>
              <button
                type="button"
                data-control="down"
                disabled={disabled || index === order.length - 1}
                aria-label={`${index + 1}번째 블록 아래로 이동`}
                onClick={() => move(index, index + 1, 'down')}
              >
                ▼
              </button>
            </span>
          </li>
        ))}
      </ol>
      <p className={styles.srOnly} aria-live="polite">{announcement}</p>
    </div>
  )
}
