import { useRef } from 'react'

import Icon from './icons'

const MIN_W = 320
const MIN_H = 200

/** 드래그 이동·크기 조절·최소화·최대화·닫기를 지원하는 GNOME 스타일 창 프레임. */
export default function Window({ id, title, icon, frame, active, onFocus, onChange, onClose, children, bounds }) {
  const drag = useRef(null)

  const start = (event, mode) => {
    if (event.button !== 0 || frame.max) return
    if (mode === 'move' && event.target.closest('button')) return
    event.preventDefault()
    onFocus(id)
    drag.current = { mode, x: event.clientX, y: event.clientY, frame: { ...frame } }
    event.currentTarget.setPointerCapture?.(event.pointerId)
  }

  const move = (event) => {
    const d = drag.current
    if (!d) return
    const dx = event.clientX - d.x
    const dy = event.clientY - d.y
    const maxW = bounds?.width ?? window.innerWidth
    const maxH = bounds?.height ?? window.innerHeight
    if (d.mode === 'move') {
      onChange(id, {
        x: Math.min(Math.max(-d.frame.w + 120, d.frame.x + dx), maxW - 80),
        y: Math.min(Math.max(0, d.frame.y + dy), maxH - 40),
      })
    } else {
      onChange(id, {
        w: Math.max(MIN_W, Math.min(maxW - d.frame.x, d.frame.w + dx)),
        h: Math.max(MIN_H, Math.min(maxH - d.frame.y, d.frame.h + dy)),
      })
    }
  }

  const end = () => { drag.current = null }

  const style = frame.max
    ? { zIndex: frame.z }
    : { left: frame.x, top: frame.y, width: frame.w, height: frame.h, zIndex: frame.z }

  return (
    <section
      className={`lq-window${active ? ' is-active' : ''}${frame.max ? ' is-max' : ''}`}
      style={style}
      onPointerDown={() => onFocus(id)}
      aria-label={title}
      hidden={frame.min || !frame.open}
    >
      <header
        className="lq-window-bar"
        onPointerDown={(event) => start(event, 'move')}
        onPointerMove={move}
        onPointerUp={end}
        onPointerCancel={end}
        onDoubleClick={(event) => { if (!event.target.closest('button')) onChange(id, { max: !frame.max }) }}
      >
        <span className="lq-window-title"><Icon name={icon} size={16} />{title}</span>
        <span className="lq-window-controls">
          <button type="button" aria-label={`${title} 최소화`} onClick={() => onChange(id, { min: true })}><Icon name="min" size={14} /></button>
          <button type="button" aria-label={`${title} ${frame.max ? '이전 크기로' : '최대화'}`} onClick={() => onChange(id, { max: !frame.max })}><Icon name="max" size={12} /></button>
          <button type="button" className="is-close" aria-label={`${title} 닫기`} onClick={() => onClose(id)}><Icon name="close" size={14} /></button>
        </span>
      </header>
      <div className="lq-window-body">{children}</div>
      {!frame.max && (
        <span
          className="lq-window-resize"
          onPointerDown={(event) => start(event, 'resize')}
          onPointerMove={move}
          onPointerUp={end}
          onPointerCancel={end}
          aria-hidden="true"
        />
      )}
    </section>
  )
}
