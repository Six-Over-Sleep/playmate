import { useEffect, useMemo, useState } from 'react'

import Icon from './icons'

const HOME = '/home/player'

function displayPath(path) {
  if (path === HOME) return '~'
  return path.startsWith(`${HOME}/`) ? `~${path.slice(HOME.length)}` : path
}

function humanSize(bytes) {
  if (bytes < 1024) return `${bytes} B`
  const units = ['KB', 'MB', 'GB', 'TB']
  let value = bytes
  let unit = -1
  while (value >= 1024 && unit < units.length - 1) {
    value /= 1024
    unit += 1
  }
  return `${value >= 10 ? value.toFixed(0) : value.toFixed(1)} ${units[unit]}`
}

// ------------------------------------------------------------------ Files
/** 조회 전용 파일 탐색기. 터미널과 같은 가상 파일 시스템 스냅숏을 보여 줄 뿐 수정 기능은 없다. */
export function FilesApp({ state }) {
  const files = useMemo(() => state?.files ?? [], [state])
  const [dir, setDir] = useState(HOME)
  const [selected, setSelected] = useState(null)
  const [showHidden, setShowHidden] = useState(false)

  const exists = (path) => path === '/' || files.some((f) => f.path === path && f.type === 'dir')
  const currentDir = exists(dir) ? dir : HOME

  const entries = useMemo(() => {
    const base = currentDir === '/' ? '/' : `${currentDir}/`
    return files
      .filter((f) => f.path.startsWith(base) && f.path.length > base.length && !f.path.slice(base.length).includes('/'))
      .filter((f) => showHidden || !f.name.startsWith('.'))
      .sort((a, b) => (a.type === b.type ? a.name.localeCompare(b.name) : a.type === 'dir' ? -1 : 1))
  }, [files, currentDir, showHidden])

  const selectedFile = files.find((f) => f.path === selected) ?? null
  useEffect(() => {
    if (selected && !files.some((f) => f.path === selected)) setSelected(null)
  }, [files, selected])

  const places = [
    ['홈', HOME], ['documents', `${HOME}/documents`], ['projects', `${HOME}/projects`],
    ['workspace', `${HOME}/workspace`], ['/var/log', '/var/log'], ['/ (루트)', '/'],
  ]
  const open = (path) => { setDir(path); setSelected(null) }
  const parent = currentDir === '/' ? '/' : currentDir.slice(0, currentDir.lastIndexOf('/')) || '/'

  return (
    <div className="lq-files">
      <aside className="lq-files-places" aria-label="위치">
        {places.map(([label, path]) => (
          <button
            key={path}
            type="button"
            className={currentDir === path ? 'is-active' : ''}
            onClick={() => open(path)}
            disabled={!exists(path)}
            title={exists(path) ? path : `${path} 없음`}
          >
            <Icon name={path === HOME ? 'home' : 'folder'} size={16} />{label}
          </button>
        ))}
        <label className="lq-files-hidden">
          <input type="checkbox" checked={showHidden} onChange={(e) => setShowHidden(e.target.checked)} />
          숨김 파일 표시
        </label>
      </aside>
      <div className="lq-files-main">
        <div className="lq-files-toolbar">
          <button type="button" onClick={() => open(parent)} disabled={currentDir === '/'} aria-label="상위 폴더">
            <Icon name="up" size={16} />
          </button>
          <div className="lq-files-path" aria-label="현재 경로">{displayPath(currentDir)}</div>
          <span className="lq-readonly-chip" title="파일 변경은 터미널 명령으로만 가능합니다">읽기 전용</span>
        </div>
        <div className="lq-files-table" role="table" aria-label={`${displayPath(currentDir)} 목록`}>
          <div className="lq-files-row is-head" role="row">
            <span role="columnheader">이름</span>
            <span role="columnheader">크기</span>
            <span role="columnheader">수정 시간</span>
            <span role="columnheader">권한</span>
          </div>
          {entries.length === 0 && <div className="lq-files-empty">비어 있는 폴더입니다.</div>}
          {entries.map((entry) => (
            <button
              type="button"
              role="row"
              key={entry.path}
              className={`lq-files-row${selected === entry.path ? ' is-selected' : ''}`}
              onClick={() => setSelected(entry.path)}
              onDoubleClick={() => entry.type === 'dir' && open(entry.path)}
              onKeyDown={(event) => { if (event.key === 'Enter' && entry.type === 'dir') open(entry.path) }}
            >
              <span role="cell" className="lq-files-name">
                <Icon
                  name={entry.type === 'dir' ? 'folder' : entry.kind === 'archive' ? 'archive' : entry.kind === 'binary' ? 'binary' : 'file'}
                  size={18}
                  className={entry.type === 'dir' ? 'is-folder' : entry.executable ? 'is-exec' : ''}
                />
                {entry.name}
              </span>
              <span role="cell">{entry.type === 'dir' ? '—' : humanSize(entry.size)}</span>
              <span role="cell">{entry.mtime}</span>
              <span role="cell" className="lq-mono">{entry.mode}</span>
            </button>
          ))}
        </div>
        {selectedFile && (
          <div className="lq-files-preview" aria-label="미리보기">
            <div className="lq-files-preview-head">
              <strong>{selectedFile.name}</strong>
              <span className="lq-mono">{selectedFile.mode} {selectedFile.owner}</span>
            </div>
            {selectedFile.type === 'dir' && <p>폴더입니다. 더블클릭하거나 Enter 로 열 수 있습니다.</p>}
            {selectedFile.type !== 'dir' && !selectedFile.readable && <p>권한이 없어 내용을 볼 수 없습니다(Permission denied).</p>}
            {selectedFile.type !== 'dir' && selectedFile.readable && selectedFile.preview == null && (
              <p>{selectedFile.kind === 'archive' ? 'tar 압축 파일입니다. tar -tf 로 목록을 확인하세요.'
                : selectedFile.kind === 'binary' ? '실행 파일(가상 바이너리)입니다.'
                  : '크기가 커서 미리보기를 제공하지 않습니다. head / tail 을 사용하세요.'}</p>
            )}
            {selectedFile.preview != null && <pre className="lq-mono">{selectedFile.preview || '(빈 파일)'}</pre>}
          </div>
        )}
      </div>
    </div>
  )
}

// ---------------------------------------------------------------- Monitor
export function MonitorApp({ state }) {
  const system = state?.system ?? {}
  const memPct = system.mem_total_kb ? Math.round((system.mem_used_kb / system.mem_total_kb) * 100) : 0
  const diskPct = system.disk_percent ?? 0
  const bars = [
    ['CPU', system.cpu_percent ?? 0, `${(system.cpu_percent ?? 0).toFixed?.(1) ?? system.cpu_percent}%`],
    ['메모리', memPct, `${humanSize((system.mem_used_kb ?? 0) * 1024)} / ${humanSize((system.mem_total_kb ?? 0) * 1024)}`],
    ['디스크 /', diskPct, `${humanSize(system.disk_used ?? 0)} / ${humanSize(system.disk_total ?? 0)}`],
  ]
  return (
    <div className="lq-monitor">
      <p className="lq-sim-note">가상 시스템 상태입니다. 실제 기기 정보가 아니며 ps · top · kill · df · free 와 같은 상태를 공유합니다.</p>
      <div className="lq-monitor-bars">
        {bars.map(([label, pct, text]) => (
          <div key={label} className={`lq-meter${pct >= 90 ? ' is-danger' : pct >= 70 ? ' is-warn' : ''}`}>
            <div className="lq-meter-head"><span>{label}</span><span>{text}</span></div>
            <div className="lq-meter-track" role="meter" aria-label={label} aria-valuenow={Math.round(pct)} aria-valuemin={0} aria-valuemax={100}>
              <span style={{ width: `${Math.min(100, pct)}%` }} />
            </div>
          </div>
        ))}
      </div>
      <h4>서비스</h4>
      <div className="lq-monitor-services">
        {(state?.services ?? []).map((svc) => (
          <div key={svc.name} className={`lq-service is-${svc.state}`}>
            <Icon name="dot" size={12} />
            <strong>{svc.name}</strong>
            <span>{svc.state}</span>
            <span className="lq-dim">{svc.main_pid ? `PID ${svc.main_pid}` : ''}</span>
          </div>
        ))}
      </div>
      <h4>프로세스</h4>
      <div className="lq-proc-table" role="table" aria-label="프로세스 목록">
        <div className="lq-proc-row is-head" role="row">
          <span role="columnheader">PID</span><span role="columnheader">USER</span><span role="columnheader">이름</span>
          <span role="columnheader">상태</span><span role="columnheader">CPU%</span><span role="columnheader">MEM</span>
        </div>
        {(state?.processes ?? []).map((proc) => (
          <div key={proc.pid} className="lq-proc-row" role="row" title={proc.command}>
            <span role="cell" className="lq-mono">{proc.pid}</span>
            <span role="cell">{proc.user}</span>
            <span role="cell">{proc.name}</span>
            <span role="cell">{proc.state}</span>
            <span role="cell" className={proc.cpu >= 50 ? 'lq-hot' : ''}>{proc.cpu.toFixed ? proc.cpu.toFixed(1) : proc.cpu}</span>
            <span role="cell">{humanSize(proc.mem_kb * 1024)}</span>
          </div>
        ))}
      </div>
    </div>
  )
}

// ----------------------------------------------------------------- Manual
export function ManualApp({ manual = [], focus }) {
  const [query, setQuery] = useState('')
  const [current, setCurrent] = useState(null)
  useEffect(() => {
    if (focus) setCurrent(focus)
  }, [focus])
  const list = manual.filter((m) => !query || m.name.includes(query) || m.summary.includes(query))
  const groups = list.reduce((acc, item) => {
    (acc[item.category] ||= []).push(item)
    return acc
  }, {})
  const page = manual.find((m) => m.name === current)
  return (
    <div className="lq-manual">
      <aside>
        <input
          type="search"
          placeholder="명령어 검색"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          aria-label="매뉴얼 검색"
        />
        <nav aria-label="명령어 목록">
          {Object.entries(groups).map(([category, items]) => (
            <div key={category} className="lq-manual-group">
              <span>{category}</span>
              {items.map((item) => (
                <button key={item.name} type="button" className={current === item.name ? 'is-active' : ''} onClick={() => setCurrent(item.name)}>
                  {item.name}
                </button>
              ))}
            </div>
          ))}
        </nav>
      </aside>
      <article className="lq-manual-page">
        {!page && (
          <div className="lq-manual-intro">
            <h3>LINUX QUEST 매뉴얼</h3>
            <p>왼쪽에서 명령어를 고르거나 터미널에서 <code>man 명령어</code>, <code>명령어 --help</code> 를 입력하세요.</p>
            <p>이 환경은 학습용 가상 셸입니다. 실제 리눅스의 모든 옵션을 지원하지는 않으며, 지원하지 않는 옵션은 오류로 안내합니다.</p>
          </div>
        )}
        {page && (
          <>
            <h3>{page.name}<small>{page.category}</small></h3>
            <p>{page.summary}</p>
            <h4>사용법</h4>
            <pre className="lq-mono">{page.usage}</pre>
            {page.options.length > 0 && (
              <>
                <h4>지원 옵션</h4>
                <dl>
                  {page.options.map((opt) => (
                    <div key={opt.flag}><dt className="lq-mono">{opt.flag}</dt><dd>{opt.text}</dd></div>
                  ))}
                </dl>
              </>
            )}
            {page.examples.length > 0 && (
              <>
                <h4>예시</h4>
                <pre className="lq-mono">{page.examples.map((ex) => `$ ${ex}`).join('\n')}</pre>
              </>
            )}
          </>
        )}
      </article>
    </div>
  )
}

// --------------------------------------------------------------- Settings
export function SettingsApp({ settings, onChange, official, mode }) {
  return (
    <div className="lq-settings">
      <section>
        <h4>터미널</h4>
        <label>
          글자 크기 <strong>{settings.fontSize}px</strong>
          <input type="range" min="12" max="20" value={settings.fontSize} onChange={(e) => onChange({ fontSize: Number(e.target.value) })} />
        </label>
        <label className="lq-radio-row">
          테마
          <select value={settings.theme} onChange={(e) => onChange({ theme: e.target.value })}>
            <option value="aubergine">Ubuntu Aubergine</option>
            <option value="black">Classic Black</option>
          </select>
        </label>
        <label className="lq-check-row">
          <input type="checkbox" checked={settings.reduceMotion} onChange={(e) => onChange({ reduceMotion: e.target.checked })} />
          애니메이션 줄이기
        </label>
      </section>
      <section>
        <h4>정보</h4>
        <dl className="lq-about">
          <div><dt>호스트</dt><dd>playmate (Virtual Lab)</dd></div>
          <div><dt>OS</dt><dd>Ubuntu 24.04 LTS 스타일 시뮬레이션</dd></div>
          <div><dt>모드</dt><dd>{mode}</dd></div>
          <div><dt>기록</dt><dd>{official ? '공식 기록 (서버 검증)' : '비공식 — 기록·XP·랭킹 미반영'}</dd></div>
        </dl>
        <p className="lq-sim-note">
          네트워크·CPU·디스크 정보는 모두 가상입니다. 입력한 명령은 실제 서버나 내 컴퓨터에서 실행되지 않고
          PLAYMATE 서버의 학습용 가상 셸 엔진에서만 처리됩니다.
        </p>
      </section>
    </div>
  )
}
