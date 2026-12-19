// 단순한 선형 SVG 아이콘(외부 아이콘 의존성 없음). 장식용이므로 aria-hidden.
const paths = {
  terminal: <><rect x="3" y="4" width="18" height="16" rx="2" /><path d="M7 9l3 3-3 3M12 15h5" /></>,
  files: <path d="M3 6a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z" />,
  mission: <><path d="M9 4h6l1 2h3v14H5V6h3z" /><path d="M9 12l2 2 4-4" /></>,
  manual: <><path d="M4 5a2 2 0 0 1 2-2h13v16H6a2 2 0 0 0-2 2z" /><path d="M8 7h7M8 11h7" /></>,
  monitor: <><rect x="3" y="4" width="18" height="13" rx="2" /><path d="M7 13l3-3 3 2 4-5M9 21h6" /></>,
  settings: <><circle cx="12" cy="12" r="3" /><path d="M12 2v3M12 19v3M2 12h3M19 12h3M4.9 4.9 7 7M17 17l2.1 2.1M4.9 19.1 7 17M17 7l2.1-2.1" /></>,
  exit: <><path d="M14 4h5v16h-5" /><path d="M10 8l-4 4 4 4M6 12h10" /></>,
  folder: <path d="M3 6a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z" />,
  file: <><path d="M6 3h8l4 4v14H6z" /><path d="M14 3v4h4" /></>,
  archive: <><rect x="4" y="4" width="16" height="16" rx="2" /><path d="M12 4v4M12 10v2M12 14v2" /></>,
  binary: <><rect x="4" y="4" width="16" height="16" rx="2" /><path d="M8 9v6M12 9h3v6h-3zM8 9" /></>,
  network: <><path d="M5 12.5a10 10 0 0 1 14 0M8 15.5a6 6 0 0 1 8 0" /><circle cx="12" cy="18.5" r="1" /></>,
  power: <><path d="M12 3v8" /><path d="M6.3 7.3a8 8 0 1 0 11.4 0" /></>,
  up: <path d="M12 19V5M6 11l6-6 6 6" />,
  home: <><path d="M4 11l8-7 8 7" /><path d="M6 10v10h12V10" /></>,
  close: <path d="M6 6l12 12M18 6 6 18" />,
  max: <rect x="5" y="5" width="14" height="14" rx="1" />,
  min: <path d="M6 18h12" />,
  hint: <><path d="M9 18h6M10 21h4" /><path d="M12 3a6 6 0 0 0-3.5 10.9V16h7v-2.1A6 6 0 0 0 12 3z" /></>,
  reset: <><path d="M4 4v6h6" /><path d="M5.6 15A8 8 0 1 0 6 7.5L4 10" /></>,
  check: <path d="M5 12l5 5 9-10" />,
  dot: <circle cx="12" cy="12" r="4" />,
  star: <path d="M12 3l2.8 5.8 6.2.9-4.5 4.4 1 6.2L12 17.4 6.5 20.3l1-6.2L3 9.7l6.2-.9z" />,
  chevron: <path d="M9 6l6 6-6 6" />,
  grid: <><rect x="4" y="4" width="6" height="6" /><rect x="14" y="4" width="6" height="6" /><rect x="4" y="14" width="6" height="6" /><rect x="14" y="14" width="6" height="6" /></>,
}

export default function Icon({ name, size = 20, className = '' }) {
  return (
    <svg
      className={`lq-icon ${className}`}
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.7"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      focusable="false"
    >
      {paths[name] || paths.dot}
    </svg>
  )
}
