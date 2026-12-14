// PLAYMATE_BOARD_REPORTS_V1
// PLAYMATE_COURSE_BOARD_PERMISSIONS_V1
import { useCallback, useEffect, useState } from 'react'
import { useNotificationCommentTarget } from '../../hooks/useNotificationCommentTarget.js'
import '../../styles/notification-target.css'
import ReactMarkdown from 'react-markdown'
import { useNavigate } from 'react-router-dom'
import remarkGfm from 'remark-gfm'
import BoardSidebar from '../../components/board/BoardSidebar'
import CommentForm from '../../components/board/CommentForm'
import CommentList from '../../components/board/CommentList'
import OwnerActionMenu from '../../components/board/OwnerActionMenu'
import AuthorActions from '../../components/message/AuthorActions'
import MessageComposeModal from '../../components/message/MessageComposeModal'
import ReportModal from '../../components/report/ReportModal'
import { reportApi } from '../../services/reportApi'
import { canMessageAuthor } from '../../utils/messages'
import { canReportContent } from '../../utils/reports'
import { mediaUrl } from '../../services/boardApi'
import { formatBoardDate } from '../../utils/board'

/** 상세 화면을 구성한다. 소유자 표시는 서버 응답을 따르고 실제 인가는 백엔드가 수행한다. */
export default function PostDetailPage({
  boards, board, post, comments, busy, memberCourse, memberCohort, onSelectBoard, onCreateBoard,
  onBack, onEdit, onDelete, onLike, onScrap, onReport, onComment, onEditComment, onDeleteComment, onLikeComment,
}) {
  const { sectionRef, targetId, targetMissing } = useNotificationCommentTarget(board.id, post.id, comments)
  const canWrite = board.can_write !== false
  const isNotice = board.name === '공지사항'
  // 쪽지·신고 대상. 모달은 게시글·댓글이 함께 쓰는 각각 하나만 두고, 버튼을 누를 때만 연다.
  const [messageTarget, setMessageTarget] = useState(null)   // { sourceType, sourceId }
  const [reportTarget, setReportTarget] = useState(null)     // { type, id }
  const [notice, setNotice] = useState('')
  const navigate = useNavigate()
  const closeMessage = useCallback(() => setMessageTarget(null), [])
  const closeReport = useCallback(() => setReportTarget(null), [])
  const composeToComment = useCallback(
    (commentId) => setMessageTarget({ sourceType: 'COMMENT', sourceId: commentId }),
    [],
  )
  const reportComment = useCallback((commentId) => setReportTarget({ type: 'COMMENT', id: commentId }), [])
  // 게시글 신고는 누적 비노출 처리(목록 이동)를 위해 게시판 훅(onReport)을 거친다. 실패 시 예외를 모달이 받는다.
  const submitReport = useCallback(
    (payload) => (payload.targetType === 'POST'
      ? onReport(payload.reasonCode, payload.detail)
      : reportApi.create(payload)),
    [onReport],
  )

  useEffect(() => {
    if (!notice) return undefined
    const timer = window.setTimeout(() => setNotice(''), 2500)
    return () => window.clearTimeout(timer)
  }, [notice])

  return (
    <main className="board-shell pm-board-dashboard pm-board-detail-page">
      <div className="pm-board-title">
        <div><h1>게시판</h1></div>
        <p>배우고, 공유하고, 함께 성장하는 PlayMate 이야기</p>
      </div>
      <div className="board-grid">
        <BoardSidebar
          boards={boards}
          memberCourse={memberCourse}
          memberCohort={memberCohort}
          busy={busy}
          selectedId={board?.id}
          onSelect={onSelectBoard}
          onCreate={onCreateBoard}
        />
        <div className="pm-board-content">
          <article className="detail-content pm-board-detail-card">
        <button className="back-link" disabled={busy} onClick={onBack}>
          ‹ {board.name} 목록으로
        </button>
        <header className="detail-head">
          <div className="detail-title-row">
            <h1>{post.title}</h1>
            {post.is_owner && canWrite && (
              <OwnerActionMenu disabled={busy} onEdit={onEdit} onDelete={onDelete} />
            )}
          </div>
          <div className="detail-meta-row">
            <p>
              <strong>{post.author_name}</strong>
              <span>{formatBoardDate(post.created_at, 'long')}</span>
            </p>
            <AuthorActions
              targetLabel="게시글"
              canMessage={canMessageAuthor(post)}
              canReport={canReportContent(post, { isNotice })}
              onMessage={() => setMessageTarget({ sourceType: 'POST', sourceId: post.id })}
              onReport={() => setReportTarget({ type: 'POST', id: post.id })}
            />
          </div>
        </header>
        <div className={`post-body ${board?.name === '공지사항' ? 'notice-markdown' : ''}`}>
          {board?.name === '공지사항' ? (
            <ReactMarkdown remarkPlugins={[remarkGfm]}>
              {post.body || ''}
            </ReactMarkdown>
          ) : (
            post.body
          )}
        </div>
        {!!post.images?.length && (
          <div className="post-images">
            {post.images.map((image) => {
              const url = mediaUrl(image.url)
              return (
                <a key={image.id} href={url} target="_blank" rel="noopener noreferrer"
                  aria-label={`${image.original_name} 원본을 새 탭에서 열기`}>
                  <img src={url} alt={image.original_name} />
                </a>
              )
            })}
          </div>
        )}
        {/* 표시 값은 서버 응답(like_count·liked_by_me·scrapped_by_me)을 그대로 사용한다. */}
        <div className="post-reactions">
          <button
            className={`button ${post.liked_by_me ? 'purple' : 'ghost'}`}
            aria-pressed={post.liked_by_me}
            disabled={busy}
            onClick={onLike}
          >
            {post.liked_by_me ? '♥' : '♡'} 공감 {post.like_count}
          </button>
          <button
            className={`button ${post.scrapped_by_me ? 'purple' : 'ghost'}`}
            aria-pressed={Boolean(post.scrapped_by_me)}
            disabled={busy}
            onClick={onScrap}
          >
            {post.scrapped_by_me ? '스크랩됨' : '스크랩'}
          </button>
        </div>
        <section className="comments" ref={sectionRef} tabIndex={-1}>
          <h2>댓글 {post.comment_count}</h2>
          {targetMissing && <p className="pm-notification-target-missing" role="status">해당 댓글이 삭제되었거나 더 이상 확인할 수 없습니다.</p>}
          {!canWrite && (
            <p className="board-course-readonly">다른 과정·기수 게시판은 댓글·답글을 작성할 수 없습니다.</p>
          )}
          <CommentList
            canReply={canWrite}
            comments={comments}
            notificationTargetId={targetId}
            busy={busy}
            onEdit={onEditComment}
            onDelete={onDeleteComment}
            onLike={onLikeComment}
            onReply={onComment}
            onComposeMessage={composeToComment}
            onReportComment={reportComment}
          />
          {canWrite && <CommentForm busy={busy} onSubmit={onComment} />}
        </section>
          </article>
        </div>
      </div>
      <MessageComposeModal
        target={messageTarget}
        onClose={closeMessage}
        onOpenConversation={(conversationId) => {
          setMessageTarget(null)
          navigate(`/messages/${conversationId}`)
        }}
      />
      <ReportModal
        target={reportTarget}
        onClose={closeReport}
        submit={submitReport}
        onReported={(_result, target) => {
          setReportTarget(null)
          // 게시글 신고 안내는 게시판 훅이 이미 띄운다(누적 비노출 시 다른 안내).
          if (target.type !== 'POST') setNotice('신고가 접수되었습니다. 운영자가 확인할게요.')
        }}
      />
      {notice && <div className="success-toast" role="status">{notice}</div>}
    </main>
  )
}
