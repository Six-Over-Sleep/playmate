export default function BookmarkButton({ questionId, bookmarks }) {
  const saved = bookmarks.ids.has(questionId)
  return <button type="button" className={`pq-bookmark${saved ? ' pq-bookmark-saved' : ''}`} aria-pressed={saved} aria-label={saved ? '문제 저장 취소' : '문제 저장'} title={saved ? '저장 취소' : '문제 저장'} disabled={!bookmarks.ready || bookmarks.pending.has(questionId)} onClick={() => bookmarks.toggle(questionId)}>
    <svg viewBox="0 0 24 24" width="19" height="19" fill={saved ? 'currentColor' : 'none'} stroke="currentColor" strokeWidth="1.8" aria-hidden="true"><path d="M6 4h12v17l-6-4-6 4z" strokeLinejoin="round"/></svg><span>{saved ? '저장됨' : '저장'}</span>
  </button>
}

