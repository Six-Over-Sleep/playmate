import { useCallback, useEffect, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { adminApi } from '../../services/adminApi'
import AdminReportsPanel from '../../components/admin/AdminReportsPanel'
import AdminContentReportsPanel from '../../components/admin/AdminContentReportsPanel'
import AdminUsagePanel from '../../components/admin/AdminUsagePanel'
import AdminMeetupXPPanel from '../../components/admin/AdminMeetupXPPanel'

const TABS = [
  { key: 'notices', label: '공지사항 관리', icon: '📢' },
  { key: 'posts', label: '게시글 관리', icon: '📝' },
  { key: 'reports', label: '신고 관리', icon: '🚨' },
  { key: 'members', label: '회원 조회', icon: '👥' },
  { key: 'usage', label: '이용 통계', icon: '📈' },
  { key: 'meetup-xp', label: '모임 XP', icon: '🎖' },
]

function date(value) {
  if (!value) return '-'
  const parsed = new Date(value)
  return Number.isNaN(parsed.getTime()) ? '-' : parsed.toLocaleDateString('ko-KR')
}


function AdminPagination({
  page, totalPages, total, onPageChange, disabled = false,
}) {
  const pages = Math.max(1, Number(totalPages) || 1)
  const current = Math.min(pages, Math.max(1, Number(page) || 1))
  const start = Math.max(1, Math.min(current - 2, pages - 4))
  const numbers = Array.from(
    { length: Math.min(5, pages) },
    (_, index) => start + index,
  )

  return (
    <nav className="admin-pagination" aria-label="Pagination">
      <span className="admin-pagination-count">
        {Number(total || 0).toLocaleString()} {'\uac74'}
      </span>
      {pages > 1 && (
        <div className="admin-pagination-buttons">
          <button type="button"
            disabled={disabled || current <= 1}
            onClick={() => onPageChange(current - 1)}>
            {'\uc774\uc804'}
          </button>
          {numbers.map((number) => (
            <button type="button" key={number}
              className={number === current ? 'active' : ''}
              aria-current={number === current ? 'page' : undefined}
              disabled={disabled}
              onClick={() => onPageChange(number)}>
              {number}
            </button>
          ))}
          <button type="button"
            disabled={disabled || current >= pages}
            onClick={() => onPageChange(current + 1)}>
            {'\ub2e4\uc74c'}
          </button>
        </div>
      )}
      <span className="admin-pagination-count">
        {current} / {pages}
      </span>
    </nav>
  )
}

export default function AdminPage() {
  const navigate = useNavigate()
  const [tab, setTab] = useState('notices')
  const [stats, setStats] = useState(null)
  const [rows, setRows] = useState([])
  const [loading, setLoading] = useState(true)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [message, setMessage] = useState('')
  const [forbidden, setForbidden] = useState(false)
  const [search, setSearch] = useState('')
  const [appliedSearch, setAppliedSearch] = useState('')
  const [noticePage, setNoticePage] = useState(1)
  const [noticeSearch, setNoticeSearch] = useState('')
  const [appliedNoticeSearch, setAppliedNoticeSearch] = useState('')
  const [postsPage, setPostsPage] = useState(1)
  const [membersPage, setMembersPage] = useState(1)
  const [memberSearch, setMemberSearch] = useState('')
  const [appliedMemberSearch, setAppliedMemberSearch] = useState('')
  const [pagination, setPagination] = useState(null)
  const [editing, setEditing] = useState(null)
  const [title, setTitle] = useState('')
  const [body, setBody] = useState('')

  const load = useCallback(async () => {
    setLoading(true)
    setError('')
    try {
      const [summary, records] = await Promise.all([
        adminApi.dashboard(),
        tab === 'notices' ? adminApi.notices(noticePage, appliedNoticeSearch)
          : tab === 'posts' ? adminApi.posts(appliedSearch, postsPage)
          : tab === 'reports' ? []
          : tab === 'usage' || tab === 'meetup-xp' ? [] : adminApi.members(membersPage, appliedMemberSearch),
      ])
      setStats(summary)
      setRows(Array.isArray(records) ? records : (records?.items || []))
      setPagination(Array.isArray(records) ? null : records)
      if (tab === 'notices' && records?.page && records.page !== noticePage) {
        setNoticePage(records.page)
      }
      setForbidden(false)
    } catch (err) {
      setRows([])
      setPagination(null)
      if (err.status === 403 || err.status === 401) {
        setForbidden(true)
      }
      setError(err.message)
    } finally {
      setLoading(false)
    }
  }, [tab, appliedSearch, postsPage, membersPage, appliedMemberSearch, noticePage, appliedNoticeSearch])

  useEffect(() => { load() }, [load])

  const changeTab = (next) => {
    setTab(next)
    setError('')
    setMessage('')
    setEditing(null)
    setTitle('')
    setBody('')
  }

  const writeNotice = async (event) => {
    event.preventDefault()
    if (!title.trim() || !body.trim() || busy) return
    setBusy(true)
    setError('')
    try {
      const data = { title: title.trim(), body: body.trim() }
      if (editing) await adminApi.updateNotice(editing.id, data)
      else await adminApi.createNotice(data)
      setMessage(editing ? '공지사항을 수정했습니다.' : '공지사항을 등록했습니다.')
      setEditing(null)
      setTitle('')
      setBody('')
      await load()
    } catch (err) {
      setError(err.message)
    } finally {
      setBusy(false)
    }
  }

  const removeNotice = async (item) => {
    if (busy || !window.confirm(`‘${item.title}’ 공지를 삭제할까요?`)) return
    setBusy(true)
    setError('')
    try {
      await adminApi.deleteNotice(item.id)
      setMessage('공지사항을 삭제했습니다.')
      if (editing?.id === item.id) {
        setEditing(null)
        setTitle('')
        setBody('')
      }
      await load()
    } catch (err) {
      setError(err.message)
    } finally {
      setBusy(false)
    }
  }

  const toggleVisibility = async (item) => {
    const hidden = !item.hidden
    if (busy || !window.confirm(`이 게시글을 ${hidden ? '숨김' : '공개'} 처리할까요?`)) return
    setBusy(true)
    setError('')
    try {
      await adminApi.setVisibility(item.id, hidden)
      setMessage(`게시글을 ${hidden ? '숨김' : '공개'} 처리했습니다.`)
      await load()
    } catch (err) {
      setError(err.message)
    } finally {
      setBusy(false)
    }
  }

  if (forbidden) {
    return (
      <main className="admin-denied">
        <h1>접근 권한이 없습니다.</h1>
        <p>관리자 계정으로 로그인해야 사용할 수 있습니다.</p>
        <button onClick={() => navigate('/board')}>게시판으로 돌아가기</button>
      </main>
    )
  }

  return (
    <main className="admin-shell">
      <div className="admin-heading">
        <div>
          <span className="admin-eyebrow">PLAYMATE ADMIN</span>
          <h1>관리자 센터</h1>
          <p>운영에 필요한 공지사항과 게시글을 관리합니다.</p>
        </div>
        <button className="admin-reload" onClick={load} disabled={busy || loading}>새로고침</button>
      </div>

      <section className="admin-stats" aria-label="운영 현황">
        {[
          ['전체 회원', stats?.members],
          ['전체 게시글', stats?.posts],
          ['모임', stats?.recruits],
          ['공지사항', stats?.notices],
        ].map(([label, value]) => (
          <div className="admin-stat" key={label}>
            <span>{label}</span><strong>{value ?? '—'}</strong>
          </div>
        ))}
      </section>

      <div className="admin-layout">
        <aside className="admin-side" aria-label="관리자 메뉴">
          {TABS.map((item) => (
            <button key={item.key} className={tab === item.key ? 'active' : ''}
              onClick={() => changeTab(item.key)} disabled={busy}>
              <span aria-hidden="true">{item.icon}</span> {item.label}
            </button>
          ))}
        </aside>
        <section className="admin-content">
          {error && <p className="admin-alert" role="alert">{error}</p>}
          {message && <p className="admin-success" role="status">{message}</p>}

          {tab === 'notices' && (
            <>
              <div className="admin-section-title">
                <h2>공지사항 관리</h2><span>관리자 전용 · 작성 / 수정 / 삭제</span>
              </div>
              <form className="admin-form" onSubmit={writeNotice}>
                <label htmlFor="admin-notice-title">제목</label>
                <input id="admin-notice-title" maxLength={100} required value={title}
                  onChange={(e) => setTitle(e.target.value)} placeholder="공지 제목을 입력해주세요." />
                <label htmlFor="admin-notice-body">내용</label>
                <textarea id="admin-notice-body" maxLength={20000} required rows={5} value={body}
                  onChange={(e) => setBody(e.target.value)} placeholder="안내 내용을 입력해주세요." />
                <div className="admin-form-actions">
                  {editing && (
                    <button type="button" className="admin-ghost" disabled={busy}
                      onClick={() => { setEditing(null); setTitle(''); setBody('') }}>수정 취소</button>
                  )}
                  <button type="submit" className="admin-primary" disabled={busy}>
                    {editing ? '공지 수정' : '공지 등록'}
                  </button>
                </div>
              </form>

              <form className="admin-search" onSubmit={(event) => {
                event.preventDefault()
                const next = noticeSearch.trim()
                setNoticePage(1)
                setAppliedNoticeSearch(next)
                if (next === appliedNoticeSearch && noticePage === 1) load()
              }}>
                <input
                  type="search"
                  maxLength={100}
                  aria-label="Notice title search"
                  placeholder={'\uacf5\uc9c0 \uc81c\ubaa9 \uac80\uc0c9'}
                  value={noticeSearch}
                  onChange={(event) => setNoticeSearch(event.target.value)}
                />
                <button type="submit" disabled={busy}>
                  {'\uac80\uc0c9'}
                </button>
              </form>
              <h3>{'\ub4f1\ub85d\ub41c \uacf5\uc9c0'} ({pagination?.total ?? rows.length})</h3>
              {loading ? <p className="admin-empty">불러오는 중…</p>
                : rows.length === 0 ? <p className="admin-empty">등록된 공지사항이 없습니다.</p>
                  : <div className="admin-list">
                    {rows.map(item => (
                      <article key={item.id} className="admin-row">
                        <div className="admin-row-main">
                          <strong>{item.title}</strong>
                          <small>{item.author_name} · {date(item.created_at)}</small>
                        </div>
                        <div className="admin-row-actions">
                          <button disabled={busy} onClick={() => {
                            setEditing(item); setTitle(item.title); setBody(item.body)
                            window.scrollTo({ top: 0, behavior: 'smooth' })
                          }}>수정</button>
                          <button disabled={busy} className="danger" onClick={() => removeNotice(item)}>삭제</button>
                        </div>
                      </article>
                    ))}
                  </div>}
            </>
          )}

          {tab === 'posts' && (
            <>
              <div className="admin-section-title">
                <h2>게시글 관리</h2><span>일반 게시판 게시글 숨김 / 복구</span>
              </div>
              <form className="admin-search" onSubmit={(event) => {
                event.preventDefault(); setPostsPage(1); setAppliedSearch(search.trim())
                if (search.trim() === appliedSearch && postsPage === 1) load()
              }}>
                <input value={search} maxLength={100} onChange={e => setSearch(e.target.value)} placeholder="게시글 제목 검색" />
                <button type="submit" disabled={busy}>검색</button>
              </form>
              {loading ? <p className="admin-empty">불러오는 중…</p>
                : rows.length === 0 ? <p className="admin-empty">조회된 게시글이 없습니다.</p>
                  : <div className="admin-list">
                    {rows.map(item => (
                      <article key={item.id} className="admin-row">
                        <div className="admin-row-main">
                          <div className="admin-inline">
                            <strong>{item.title}</strong>
                            <span className={item.hidden ? 'admin-badge hidden' : 'admin-badge'}>
                              {item.hidden ? '숨김' : '공개'}
                            </span>
                          </div>
                          <small>{item.board_name} · {item.author_name} · {date(item.created_at)}</small>
                        </div>
                        <div className="admin-row-actions">
                          {!item.hidden && <button disabled={busy} onClick={() => navigate(`/board/${item.board_id}/posts/${item.id}`)}>보기</button>}
                          <button disabled={busy} className={item.hidden ? '' : 'danger'} onClick={() => toggleVisibility(item)}>
                            {item.hidden ? '복구' : '숨김'}
                          </button>
                        </div>
                      </article>
                    ))}
                  </div>}
            </>
          )}

          {tab === 'reports' && (
            <>
              <AdminReportsPanel />
              <AdminContentReportsPanel />
            </>
          )}

          {tab === 'usage' && <AdminUsagePanel />}

          {tab === 'meetup-xp' && <AdminMeetupXPPanel />}

          {tab === 'members' && (
            <>
              <div className="admin-section-title"><h2>회원 조회</h2><span>권한 변경은 지원하지 않습니다.</span></div>
              <form className="admin-search" onSubmit={(event) => {
                event.preventDefault()
                const next = memberSearch.trim()
                setMembersPage(1)
                setAppliedMemberSearch(next)
                if (next === appliedMemberSearch && membersPage === 1) load()
              }}>
                <input
                  type="search"
                  aria-label="Member search"
                  placeholder={'\ub2c9\ub124\uc784 \ub610\ub294 \ud68c\uc6d0 ID \uac80\uc0c9'}
                  value={memberSearch}
                  onChange={(event) => setMemberSearch(event.target.value)}
                />
                <button type="submit" disabled={busy}>
                  {'\uac80\uc0c9'}
                </button>
              </form>

              {loading ? <p className="admin-empty">불러오는 중…</p>
                : rows.length === 0 ? <p className="admin-empty">조회된 회원이 없습니다.</p>
                  : <div className="admin-table-wrap">
                    <table className="admin-table">
                      <thead><tr><th>ID</th><th>닉네임</th><th>권한</th><th>상태</th><th>가입일</th></tr></thead>
                      <tbody>{rows.map(item => (
                        <tr key={item.member_id}>
                          <td>{item.member_id}</td>
                          <td>{item.nickname || '-'}</td>
                          <td><span className="admin-badge">{item.role_code || 'USER'}</span></td>
                          <td>{item.member_status || '-'}</td>
                          <td>{date(item.created_at)}</td>
                        </tr>
                      ))}</tbody>
                    </table>
                  </div>}
            </>
          )}

          {!loading && !error && pagination &&
            (tab === 'posts' || tab === 'members' || tab === 'notices') && (
              <AdminPagination
                page={pagination.page}
                totalPages={pagination.total_pages}
                total={pagination.total}
                onPageChange={tab === 'posts' ? setPostsPage : tab === 'members' ? setMembersPage : setNoticePage}
                disabled={busy}
              />
            )}
        </section>
      </div>
    </main>
  )
}
