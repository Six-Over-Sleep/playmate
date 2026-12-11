import { useCallback, useEffect, useRef, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { adminApi } from '../../services/adminApi'
import { REPORT_REASON_LABELS } from '../../utils/reportPolicy'

const STATUS_TABS = [
  { key: 'PENDING', label: '미처리' },
  { key: 'RESOLVED', label: '처리 완료' },
  { key: 'ALL', label: '전체' },
]
const TYPE_LABELS = { COMMENT: '댓글', MESSAGE: '익명 쪽지' }

function timestamp(value) {
  if (!value) return '-'
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? '-' : date.toLocaleString('ko-KR', { dateStyle: 'medium', timeStyle: 'short' })
}

/**
 * 관리자 전용 댓글·익명 쪽지 신고 검토(#213). 게시글 신고는 위의 기존 신고 관리 목록에서 처리한다.
 * 상세를 열면 신고 시점의 본문(스냅샷)을 보여준다. 원문이 삭제돼도 남아 있다.
 * 처리 완료/미처리 상태만 바꾸고, 콘텐츠 삭제·회원 제재는 자동으로 하지 않는다.
 */
export default function AdminContentReportsPanel() {
  const navigate = useNavigate()
  const [status, setStatus] = useState('PENDING')
  const [page, setPage] = useState(1)
  const [data, setData] = useState(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [openId, setOpenId] = useState(null)
  const [details, setDetails] = useState({})
  const [busyId, setBusyId] = useState(null)
  const version = useRef(0)

  const load = useCallback(async () => {
    const requestId = ++version.current
    setLoading(true)
    setError('')
    try {
      const result = await adminApi.contentReports(status, page)
      if (requestId === version.current) setData(result)
    } catch (err) {
      if (requestId === version.current) {
        setData(null)
        setError(err.message || '신고 목록을 불러오지 못했습니다.')
      }
    } finally {
      if (requestId === version.current) setLoading(false)
    }
  }, [status, page])

  useEffect(() => {
    load()
    return () => { version.current += 1 }
  }, [load])

  async function toggleDetail(reportId) {
    if (openId === reportId) {
      setOpenId(null)
      return
    }
    setOpenId(reportId)
    if (details[reportId]) return
    try {
      const detail = await adminApi.contentReport(reportId)
      setDetails((prev) => ({ ...prev, [reportId]: detail }))
    } catch (err) {
      setError(err.message || '신고 상세를 불러오지 못했습니다.')
    }
  }

  async function changeStatus(report) {
    if (busyId != null) return
    const next = report.status === 'PENDING' ? 'RESOLVED' : 'PENDING'
    setBusyId(report.report_id)
    setError('')
    setNotice('')
    try {
      const updated = await adminApi.updateContentReport(report.report_id, next)
      setDetails((prev) => ({ ...prev, [report.report_id]: updated }))
      setNotice(next === 'RESOLVED' ? '처리 완료로 변경했습니다.' : '미처리로 되돌렸습니다.')
      await load()
    } catch (err) {
      setError(err.message || '상태를 변경하지 못했습니다.')
    } finally {
      setBusyId(null)
    }
  }

  const items = data?.items || []

  return (
    <div className="admin-reports-panel admin-content-reports">
      <div className="admin-section-title">
        <h2>댓글·쪽지 신고</h2>
        <span>미처리 {data?.pending_total ?? 0}건 · 신고 시점의 내용을 보관합니다.</span>
      </div>

      <div className="admin-reports-toolbar" role="group" aria-label="신고 처리 상태">
        {STATUS_TABS.map((tab) => (
          <button key={tab.key} type="button" className={status === tab.key ? 'active' : ''}
            aria-pressed={status === tab.key} disabled={loading}
            onClick={() => { setPage(1); setStatus(tab.key) }}>
            {tab.label}
          </button>
        ))}
        <button type="button" onClick={load} disabled={loading}>새로고침</button>
      </div>

      {error && <p className="admin-alert" role="alert">{error}</p>}
      {notice && <p className="admin-success" role="status">{notice}</p>}

      {loading ? <p className="admin-empty">신고 내역을 불러오는 중…</p>
        : items.length === 0 ? <p className="admin-empty">해당 상태의 댓글·쪽지 신고가 없습니다.</p>
          : (
            <div className="admin-reports-list">
              {items.map((report) => {
                const detail = details[report.report_id]
                return (
                  <article className="admin-report-card" key={report.report_id}>
                    <div className="admin-report-card-head">
                      <div className="admin-report-title">
                        <h3>{TYPE_LABELS[report.target_type]} #{report.target_id}</h3>
                        <p>
                          신고자 {report.reporter_name} · 작성자 {report.reported_name} · {timestamp(report.created_at)}
                        </p>
                      </div>
                      <div className="admin-report-badges">
                        <span className="admin-report-reason-tag">{REPORT_REASON_LABELS[report.reason] || report.reason}</span>
                        <span className={`admin-badge${report.status === 'RESOLVED' ? ' hidden' : ''}`}>
                          {report.status === 'RESOLVED' ? '처리 완료' : '미처리'}
                        </span>
                      </div>
                    </div>
                    <div className="admin-report-history">
                      <p>{report.preview}</p>
                      {report.details && <p className="admin-report-details">신고 사유: {report.details}</p>}
                      {openId === report.report_id && detail && (
                        <div className="admin-report-reason">
                          <h4>신고 시점 내용{detail.target_exists ? '' : ' (원문 삭제됨)'}</h4>
                          <p style={{ whiteSpace: 'pre-wrap' }}>{detail.content_snapshot}</p>
                          {detail.resolved_at && <p>처리 시각 {timestamp(detail.resolved_at)}</p>}
                        </div>
                      )}
                    </div>
                    <div className="admin-row-actions admin-report-actions">
                      <button type="button" onClick={() => toggleDetail(report.report_id)}>
                        {openId === report.report_id ? '상세 닫기' : '상세 보기'}
                      </button>
                      {report.board_id && report.post_id && (
                        <button type="button" onClick={() => navigate(`/board/${report.board_id}/posts/${report.post_id}`)}>
                          원문 게시글 보기
                        </button>
                      )}
                      <button type="button" className={report.status === 'PENDING' ? 'danger' : ''}
                        disabled={busyId != null} onClick={() => changeStatus(report)}>
                        {busyId === report.report_id ? '처리 중…' : report.status === 'PENDING' ? '처리 완료' : '미처리로 되돌리기'}
                      </button>
                    </div>
                  </article>
                )
              })}
            </div>
          )}

      {!loading && data && (page > 1 || data.has_next) && (
        <nav className="admin-pagination" aria-label="댓글·쪽지 신고 페이지">
          <div className="admin-pagination-buttons">
            <button type="button" disabled={page <= 1} onClick={() => setPage(page - 1)}>이전</button>
            <button type="button" className="active" aria-current="page">{page}</button>
            <button type="button" disabled={!data.has_next} onClick={() => setPage(page + 1)}>다음</button>
          </div>
        </nav>
      )}
    </div>
  )
}
