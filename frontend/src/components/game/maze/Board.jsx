import styles from './maze.module.css'

export function Heart({ on }) {
  return (
    <svg viewBox="0 0 24 24" aria-hidden="true" className={on ? styles.heartOn : styles.heartOff}>
      <path d="M12 21s-7.5-4.6-9.6-9.2C.9 8.4 3 4.5 6.7 4.5c2.2 0 3.6 1.2 5.3 3 1.7-1.8 3.1-3 5.3-3 3.7 0 5.8 3.9 4.3 7.3C19.5 16.4 12 21 12 21z" />
    </svg>
  )
}

const FOX = { fur: '#ff8a3c', shade: '#d8641c', cream: '#fff6ea', ink: '#14212e' }
const line = { stroke: FOX.ink, strokeWidth: 2.2, strokeLinejoin: 'round', strokeLinecap: 'round' }

/** 미로를 달리는 여우 캐릭터. 칸 크기에 맞춰 늘어나도록 viewBox만 쓴다. */
function Hero() {
  return (
    <svg viewBox="0 0 64 64" role="img" aria-label="여우 캐릭터">
      <ellipse cx="32" cy="60" rx="17" ry="3" fill="rgba(0,0,0,.2)" />
      <ellipse cx="51" cy="44" rx="8" ry="13" fill={FOX.fur} {...line} transform="rotate(40 51 44)" />
      <ellipse cx="57" cy="37" rx="4" ry="5" fill="#fff" transform="rotate(40 57 37)" />
      <ellipse cx="24" cy="56" rx="6" ry="4" fill={FOX.shade} {...line} />
      <ellipse cx="40" cy="56" rx="6" ry="4" fill={FOX.shade} {...line} />
      <ellipse cx="32" cy="47" rx="14" ry="11" fill={FOX.fur} {...line} />
      <ellipse cx="32" cy="50" rx="8" ry="6.5" fill={FOX.cream} />
      <ellipse cx="19" cy="46" rx="4" ry="5" fill={FOX.fur} {...line} transform="rotate(25 19 46)" />
      <ellipse cx="45" cy="46" rx="4" ry="5" fill={FOX.fur} {...line} transform="rotate(-25 45 46)" />
      <path d="M11 22L12 1 29 12z" fill={FOX.fur} {...line} />
      <path d="M53 22L52 1 35 12z" fill={FOX.fur} {...line} />
      <path d="M15 17l1-10 8 6z" fill={FOX.cream} />
      <path d="M49 17l-1-10-8 6z" fill={FOX.cream} />
      <ellipse cx="32" cy="27" rx="20" ry="17" fill={FOX.fur} {...line} />
      <path d="M14 31q18 14 36 0q-2 9-18 11q-16-2-18-11z" fill={FOX.shade} opacity=".35" />
      <ellipse cx="23.5" cy="28" rx="3.2" ry="4" fill={FOX.ink} />
      <ellipse cx="40.5" cy="28" rx="3.2" ry="4" fill={FOX.ink} />
      <circle cx="24.6" cy="26.4" r="1.3" fill="#fff" />
      <circle cx="41.6" cy="26.4" r="1.3" fill="#fff" />
      <ellipse cx="32" cy="35" rx="8.5" ry="6" fill={FOX.cream} />
      <path d="M30 32.5h4l-2 2.2z" fill={FOX.ink} stroke={FOX.ink} strokeWidth="1.2" strokeLinejoin="round" />
      <path d="M28.5 36q1.8 2 3.5 0q1.7 2 3.5 0" fill="none" {...line} strokeWidth="1.6" />
      <ellipse cx="17.5" cy="34" rx="3.2" ry="2" fill="#ff8a8a" opacity=".55" />
      <ellipse cx="46.5" cy="34" rx="3.2" ry="2" fill="#ff8a8a" opacity=".55" />
      <ellipse cx="22" cy="16" rx="6" ry="2.6" fill="#fff" opacity=".45" transform="rotate(-15 22 16)" />
    </svg>
  )
}

function ExitDoor() {
  return (
    <svg className={styles.exit} viewBox="0 0 40 40" role="img" aria-label="출구">
      <rect x="6" y="6" width="28" height="30" rx="4" style={{ fill: 'var(--maze-blue)' }} />
      <rect x="10" y="10" width="20" height="26" rx="2" style={{ fill: 'var(--maze-dark)' }} />
      <path d="M10 36V10h20v26" fill="none" strokeWidth="2" style={{ stroke: 'var(--maze-yellow)' }} />
      <circle cx="25" cy="24" r="1.8" style={{ fill: 'var(--maze-yellow)' }} />
      <path d="M14 4h14l-3 3 3 3H14z" style={{ fill: 'var(--maze-red)' }} />
    </svg>
  )
}

/** 미로 판. 위치·발자국·목표 칸은 부모가 계산해 넘긴다. */
export default function Board({ level, pos, trail, target, bump }) {
  const n = level.map.length
  const trailSet = new Set(trail.map(p => p.join()))
  const targetKey = target?.join()
  // 칸 사이 간격(CSS --maze-gap)을 빼고 칸 크기만큼 캐릭터를 옮긴다.
  const place = v => `calc(var(--maze-gap) + ${v} * (100% - var(--maze-gap)) / ${n})`
  const size = `calc((100% - var(--maze-gap)) / ${n} - var(--maze-gap))`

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
