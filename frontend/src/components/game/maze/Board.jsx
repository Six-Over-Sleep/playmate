import styles from './code-runner.module.css'

export function Heart({ on }) {
  return (
    <svg viewBox="0 0 24 24" aria-hidden="true" className={on ? styles.heartOn : styles.heartOff}>
      <path d="M12 21s-7.5-4.6-9.6-9.2C.9 8.4 3 4.5 6.7 4.5c2.2 0 3.6 1.2 5.3 3 1.7-1.8 3.1-3 5.3-3 3.7 0 5.8 3.9 4.3 7.3C19.5 16.4 12 21 12 21z" />
    </svg>
  )
}

function Hero() {
  return (
    <svg viewBox="0 0 40 40" role="img" aria-label="캐릭터">
      <ellipse cx="20" cy="36.5" rx="11" ry="2.6" fill="rgba(0,0,0,.25)" />
      <rect x="18.6" y="2" width="2.8" height="6" rx="1.4" fill="#14212e" />
      <circle cx="20" cy="2.6" r="2.4" fill="#ff5a3c" />
      <rect x="6" y="7" width="28" height="27" rx="9" fill="#ffd43b" />
      <path d="M6 22h28v3a9 9 0 0 1-9 9H15a9 9 0 0 1-9-9z" fill="#f0b800" />
      <rect x="10" y="12" width="20" height="10" rx="5" fill="#14212e" />
      <circle cx="15.5" cy="17" r="2.3" fill="#7fe3ff" />
      <circle cx="24.5" cy="17" r="2.3" fill="#7fe3ff" />
      <rect x="11" y="8.5" width="8" height="2" rx="1" fill="#fff6c2" />
    </svg>
  )
}

function ExitDoor() {
  return (
    <svg className={styles.exit} viewBox="0 0 40 40" role="img" aria-label="출구">
      <rect x="6" y="6" width="28" height="30" rx="4" fill="#2b5b84" />
      <rect x="10" y="10" width="20" height="26" rx="2" fill="#14212e" />
      <path d="M10 36V10h20v26" fill="none" stroke="#ffd43b" strokeWidth="2" />
      <circle cx="25" cy="24" r="1.8" fill="#ffd43b" />
      <path d="M14 4h14l-3 3 3 3H14z" fill="#ff5a3c" />
    </svg>
  )
}

/** 미로 판. 위치·발자국·목표 칸은 부모가 계산해 넘긴다. */
export default function Board({ level, pos, trail, target, bump }) {
  const n = level.map.length
  const trailSet = new Set(trail.map(p => p.join()))
  const targetKey = target?.join()
  // 칸 사이 간격(4px)을 빼고 칸 크기만큼 캐릭터를 옮긴다.
  const place = v => `calc(4px + ${v} * (100% - 4px) / ${n})`
  const size = `calc((100% - 4px) / ${n} - 4px)`

  return (
    <div className={styles.board} style={{ gridTemplateColumns: `repeat(${n}, minmax(0, 1fr))` }}>
      {level.map.flatMap((row, r) => [...row].map((ch, c) => {
        const key = `${r},${c}`
        const classes = [
          styles.cell,
          ch === '#' && styles.wall,
          trailSet.has(key) && styles.trail,
          key === targetKey && styles.target,
        ].filter(Boolean).join(' ')
        return <div key={key} className={classes}>{ch === 'E' && <ExitDoor />}</div>
      }))}
      <div
        className={`${styles.hero} ${bump ? styles.bump : ''}`}
        style={{ width: size, height: size, left: place(pos[1]), top: place(pos[0]) }}
      >
        <Hero />
      </div>
    </div>
  )
}

/** 난이도 카드의 작은 미리보기 지도. */
export function MiniMap({ level }) {
  const n = level.map.length
  return (
    <div className={styles.mini} style={{ gridTemplateColumns: `repeat(${n}, 1fr)` }} aria-hidden="true">
      {level.map.join('').split('').map((ch, i) => (
        <i key={i} className={{ '#': styles.miniWall, E: styles.miniExit, S: styles.miniStart }[ch] || ''} />
      ))}
    </div>
  )
}
