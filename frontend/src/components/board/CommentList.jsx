// PLAYMATE_COMMENT_AVATAR_V1
// PLAYMATE_COURSE_BOARD_PERMISSIONS_V1
// PLAYMATE_COMMENT_ANON_EDIT_V2
// PLAYMATE_BOARD_ANONYMOUS_V1
import { useState } from 'react'
import { useCommentEditor } from '../../hooks/board/useBoardForms'
import { formatBoardDate } from '../../utils/board'
import { canManageComment, canReplyTo, commentAuthorClass } from '../../utils/commentReply'
import CommentBodyText from '../comment/CommentBodyText'
import DefaultAvatar from './DefaultAvatar'
import CommentForm from './CommentForm'
import AuthorActions from '../message/AuthorActions'
import { canMessageAuthor } from '../../utils/messages'
import { canReportContent } from '../../utils/reports'
import OwnerActionMenu from './OwnerActionMenu'

import { mediaUrl } from '../../services/boardApi'
/**
 * 댓글 한 개의 표시와 편집 UI. 서버가 내려준 is_owner로 기존 버튼 표시를 유지한다.
 * 서버가 부모 → 대댓글 순서로 내려주므로 parent_comment_id가 있으면 들여쓰기만 한다.
 * 원댓글·대댓글 모두에 답글을 달 수 있지만 서버가 원댓글 아래 2단계로 저장하므로 들여쓰기는 한 단계뿐이다.
 * 답글 입력창은 목록 전체에서 하나만 열린다(대상을 바꾸면 새 대상으로 옮겨진다).
 */
/** 익명 댓글은 사진을 공개하지 않습니다. 사진이 없거나 실패하면 사람 실루엣 기본 프로필로 대체합니다. */
function CommentAvatar({ comment }) {
  if (comment.is_anonymous) return <DefaultAvatar seed={comment.author_name} />
  return <MemberAvatar comment={comment} />
}

function MemberAvatar({ comment }) {
  const url = !comment.is_anonymous && !comment.is_deleted
    ? comment.author_avatar_url
    : null
  const [failedUrl, setFailedUrl] = useState(null)
  const showImage = Boolean(url) && failedUrl !== url

  // 프로필 사진이 없거나 불러오지 못한 실명 회원도 글자 대신 사람 실루엣 기본 프로필을 쓴다.
  if (!showImage) return <DefaultAvatar seed={comment.author_name} />

  return (
    <div className="comment-avatar has-photo">
      <img
        src={mediaUrl(url)}
        alt=""
        referrerPolicy="no-referrer"
        onError={() => setFailedUrl(url)}
      />
    </div>
  )
}

function Comment({
  comment, busy, onEdit, onDelete, onLike, onReply, canReply, replying, onToggleReply, onComposeMessage, onReportComment, notificationTarget,
}) {
  const editor = useCommentEditor(comment, busy, onEdit)
  const isReply = Boolean(comment.parent_comment_id)

  /**
   * 이 댓글을 직접 대상으로 답글을 보낸다(reply_to_comment_id). 원댓글은 서버가 계산한다.
   * 성공 응답을 받았을 때만 입력창을 닫는다. 실패하면 초안이 남는다.
   */
  async function submitReply(body, _parentCommentId, isAnonymous = false) {
    const result = await onReply(body, null, isAnonymous, comment.id)
    if (result) onToggleReply(null)
    return result
  }

  // 삭제된 부모 댓글은 살아 있는 대댓글이 있을 때만 서버가 자리표시로 내려준다.
  if (comment.is_deleted) {
    return (
      <article className="comment deleted">
        <DefaultAvatar color="#c3c9d4" />
        <div className="comment-content">
          <p>삭제된 댓글입니다.</p>
        </div>
      </article>
    )
  }

  return (
    <article className={`${isReply ? 'comment reply' : 'comment'}${notificationTarget ? ' pm-notification-target' : ''}`}
      data-notification-comment-id={comment.id} tabIndex={notificationTarget ? -1 : undefined}>
      <CommentAvatar comment={comment} />
      <div className="comment-content">
        <div className="comment-head">
          <div className="comment-meta">
            <strong className={commentAuthorClass(comment)}>{comment.author_name}</strong>
            <time>{formatBoardDate(comment.created_at)}</time>
          </div>
          {!editor.editing && canReply && canManageComment(comment) && (
            <OwnerActionMenu
              disabled={busy}
              onEdit={editor.startEditing}
              onDelete={() => onDelete(comment.id)}
            />
          )}
          {/* 쪽지는 이 댓글의 실제 작성자에게, 신고는 이 댓글에 대해. 대상 ID는 댓글 ID뿐이다. */}
          <AuthorActions
            targetLabel={comment.parent_comment_id ? '답글' : '댓글'}
            canMessage={Boolean(onComposeMessage) && canMessageAuthor(comment)}
            canReport={Boolean(onReportComment) && canReportContent(comment)}
            onMessage={() => onComposeMessage(comment.id)}
            onReport={() => onReportComment(comment.id)}
          />
        </div>
        {editor.editing ? (
          <div className="inline-edit">
            <div className="board-comment-edit-fields">
              <textarea
                aria-label="댓글 수정 내용"
                value={editor.body}
                maxLength={2000}
                disabled={busy}
                onChange={(event) => editor.setBody(event.target.value)}
              />
              <label className="board-anonymous-option">
                <input
                  type="checkbox"
                  checked={editor.isAnonymous}
                  disabled={busy}
                  onChange={(event) => editor.setIsAnonymous(event.target.checked)}
                />
                익명으로 표시
              </label>
            </div>
            <button type="button" disabled={busy || !editor.body.trim()} onClick={editor.save}>저장</button>
            <button type="button" disabled={busy} onClick={editor.cancelEditing}>취소</button>
          </div>
        ) : (
          <p><CommentBodyText comment={comment} /></p>
        )}
        {!editor.editing && (
          <div className="comment-actions">
            {onLike && (
              <button
                type="button"
                className={`comment-like${comment.liked_by_me ? ' liked' : ''}`}
                aria-pressed={Boolean(comment.liked_by_me)}
                aria-label={`댓글 공감 ${comment.like_count ?? 0}`}
                disabled={busy}
                onClick={() => onLike(comment.id)}
              >
                {comment.liked_by_me ? '♥' : '♡'} {comment.like_count ?? 0}
              </button>
            )}
            {canReply && canReplyTo(comment) && (
              <button disabled={busy} onClick={() => onToggleReply(replying ? null : comment.id)}>
                {replying ? '답글 취소' : '답글'}
              </button>
            )}
          </div>
        )}
        {replying && (
          <CommentForm
            busy={busy}
            onSubmit={submitReply}
            placeholder={`${comment.author_name || '익명'}님에게 답글을 입력해주세요.`}
            submitLabel="답글 작성"
          />
        )}
      </div>
    </article>
  )
}

/** 서버의 댓글 순서와 id를 유지해 편집 중인 댓글의 상태가 다른 댓글로 이동하지 않게 한다. */
export default function CommentList({
  comments, busy, onEdit, onDelete, onLike, onReply, canReply = true, onComposeMessage, onReportComment, notificationTargetId = null,
}) {
  // 답글 대상 댓글 id. 다른 댓글의 답글을 누르면 대상이 바뀌고, 취소·작성 성공 시 null로 초기화한다.
  const [replyTargetId, setReplyTargetId] = useState(null)

  if (!comments.length) return <p className="empty-state compact">첫 댓글을 남겨보세요.</p>

  return (
    <div>
      {comments.map((comment) => (
        <Comment
          key={comment.id}
          comment={comment}
          notificationTarget={notificationTargetId === comment.id}
          busy={busy}
          onEdit={onEdit}
          onDelete={onDelete}
          onLike={onLike}
          onReply={onReply}
          canReply={canReply}
          replying={replyTargetId === comment.id}
          onToggleReply={setReplyTargetId}
          onComposeMessage={onComposeMessage}
          onReportComment={onReportComment}
        />
      ))}
    </div>
  )
}
