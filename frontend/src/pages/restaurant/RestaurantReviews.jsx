import { useCallback, useEffect, useId, useRef, useState } from 'react'
import DefaultAvatar from '../../components/board/DefaultAvatar'
import { RestaurantPagination, RestaurantStatus } from '../../components/restaurant/RestaurantUI'
import { useRestaurantQuery, useRestaurantSession } from '../../components/restaurant/RestaurantSession'
import { resolveMediaUrl } from '../../config/api'
import { restaurantApi } from '../../services/restaurantApi'
import { formatBoardDate } from '../../utils/board'
import { pendingReviewDraft } from './reviewDraft'

const PAGE_SIZE = 10
const MAX_LENGTH = 500

const RESTORED_NOTICE = '가게 정보를 다시 불러오는 동안 작성하던 후기를 보관해 두었어요. 내용을 확인하고 저장해야 반영돼요.'

// draft가 있으면 사용자가 작성 중이던 내용을 우선해 편집기를 채웁니다.
// 입력이 바뀔 때마다 저장하지 않은 초안을 부모에 알려, 상세 재조회로 이 영역이 사라져도 초안을 보존할 수 있게 합니다.
function ReviewEditor({ review, draft, busy, onSave, onCancel, onDraftChange }) {
  const initial = draft ?? review
  const [rating, setRating] = useState(initial?.rating ?? 0)
  const [content, setContent] = useState(initial?.content ?? '')
  useEffect(() => {
    onDraftChange(pendingReviewDraft({ review, rating, content }))
  }, [review, rating, content, onDraftChange])
  const id = useId()
  const trimmed = content.trim()
  const length = [...trimmed].length
  return <form className="restaurant-review-editor" onSubmit={(event) => {
    event.preventDefault()
    if (rating && length > 0 && length <= MAX_LENGTH) onSave({ rating, content: trimmed })
  }}>
    <fieldset disabled={busy}>
      <legend>별점</legend>
      <div className="restaurant-stars">
        {[1, 2, 3, 4, 5].map((value) => <label key={value}>
          <input type="radio" name={id} value={value} checked={rating === value} onChange={() => setRating(value)} />
          <span className={value <= rating ? 'filled' : ''} aria-hidden="true">★</span>
          <span className="restaurant-sr-only">{value}점</span>
        </label>)}
      </div>
    </fieldset>
    <label htmlFor={`${id}-content`}>후기 내용</label>
    <textarea id={`${id}-content`} value={content} onChange={(event) => setContent(event.target.value)} rows={4} disabled={busy}
      placeholder="맛, 양, 가격, 분위기 등 다른 수강생에게 도움이 될 내용을 적어 주세요." />
    <div className="restaurant-editor-actions">
      <span className={length > MAX_LENGTH ? 'restaurant-error' : ''}>{length} / {MAX_LENGTH}자</span>
      <button className="restaurant-button" type="button" onClick={onCancel} disabled={busy}>취소</button>
      <button className="restaurant-button restaurant-primary" type="submit" disabled={busy || !rating || !length || length > MAX_LENGTH}>
        {busy ? '저장 중…' : review ? '수정 저장' : '후기 등록'}
      </button>
    </div>
  </form>
}

// 게시판과 같은 resolveMediaUrl로 상대 경로 프로필 이미지를 백엔드 주소로 바꿉니다.
function ReviewAvatar({ review }) {
  const [failed, setFailed] = useState(false)
  const src = review.author_avatar_url ? resolveMediaUrl(review.author_avatar_url) : null
  if (!src || failed) return <DefaultAvatar seed={review.author_name} />
  return <img src={src} alt="" width="36" height="36" onError={() => setFailed(true)} />
}

export default function RestaurantReviews({ restaurant, onChanged, onRestaurantGone, onDraftLost, restoredDraft, onDraftRestored }) {
  const id = restaurant.restaurant_id
  const { onUnauthorized } = useRestaurantSession()
  const [page, setPage] = useState(1)
  // 가게가 다시 보이게 되어 이 영역이 새로 그려지면, 보관해 둔 초안으로 편집기를 다시 엽니다(자동 저장은 하지 않음).
  const [editor, setEditor] = useState(() => restoredDraft
    ? { key: 0, review: restaurant.my_review ?? null, draft: restoredDraft, notice: RESTORED_NOTICE }
    : null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [announcement, setAnnouncement] = useState('')
  const lock = useRef(false)
  const editorKey = useRef(0)
  // 열려 있는 편집기의 저장하지 않은 초안. 명시적 저장 성공·취소·다른 편집 시작 시 비웁니다.
  const draftRef = useRef(null)
  const trackDraft = useCallback((draft) => { draftRef.current = draft }, [])
  const draftLost = useRef(onDraftLost)
  useEffect(() => {
    draftLost.current = onDraftLost
  }, [onDraftLost])
  useEffect(() => {
    if (restoredDraft) onDraftRestored?.()
    // 첫 마운트 때 한 번만 넘겨받습니다.
  }, [])
  // 상세 자동 재조회가 404 등으로 이 영역을 내리면(언마운트) 작성 중이던 초안을 부모에 넘겨 안내 화면에서 보여 줍니다.
  // 같은 상세 화면 안에서만 유효하며, 다른 가게·회원으로 바뀌면 부모도 새로 만들어져 이전 초안이 섞이지 않습니다.
  useEffect(() => () => {
    if (draftRef.current) draftLost.current?.(draftRef.current)
  }, [])
  // 다른 가게로 이동하거나 화면을 떠난 뒤 늦게 끝난 저장 요청은 복구 조회를 다시 보내지 않습니다.
  const mounted = useRef(false)
  useEffect(() => {
    mounted.current = true
    return () => { mounted.current = false }
  }, [])
  const list = useRestaurantQuery(useCallback(
    (signal) => restaurantApi.reviews(id, { page, page_size: PAGE_SIZE }, signal),
    [id, page],
  ))
  const myReview = restaurant.my_review
  const lastPage = list.data ? Math.max(1, Math.ceil(list.data.total / PAGE_SIZE)) : null
  useEffect(() => {
    if (lastPage != null && page > lastPage) setPage(lastPage)
  }, [lastPage, page])

  function showEditor(review, { draft = null, notice = '' } = {}) {
    draftRef.current = null
    editorKey.current += 1
    setEditor({ key: editorKey.current, review, draft, notice })
  }

  // 409·404 이후에는 상세를 직접 다시 조회해 "음식점 비공개·삭제"와 "후기 없음"을 서버 상태로 구분합니다.
  // 작성 중이던 내용(draft)은 어떤 경우에도 버리거나 자동 저장하지 않습니다.
  async function recover(failure, kind, draft) {
    if (!mounted.current) return
    let fresh
    try {
      fresh = await restaurantApi.detail(id)
    } catch (reloadFailure) {
      if (reloadFailure.status === 404) {
        onRestaurantGone?.(draft)
        return
      }
      if (reloadFailure.status === 401) {
        onUnauthorized()
        return
      }
      setError(`${failure.message} 최신 정보를 불러오지 못했어요. 잠시 후 다시 시도해 주세요.`)
      return
    }
    if (!mounted.current) return

    const mine = fresh.my_review ?? null
    onChanged({ review: mine, rating_avg: fresh.rating_avg, review_count: fresh.review_count })
    setPage(1)
    list.reload()

    if (kind === 'delete') {
      closeEditor()
      setAnnouncement(mine
        ? '삭제하려던 후기가 이미 바뀌어 있었어요. 최신 내 후기를 다시 불러왔어요.'
        : '이미 삭제된 후기예요. 최신 후기 목록을 다시 불러왔어요.')
      return
    }
    if (mine) {
      showEditor(mine, {
        draft,
        notice: kind === 'create'
          ? '이 가게에 이미 남긴 후기가 있어 수정 화면으로 바꿨어요. 작성하던 내용은 그대로 두었고, 저장해야 기존 후기가 이 내용으로 바뀌어요.'
          : '수정하려던 후기가 다른 곳에서 바뀌었어요. 작성하던 내용은 그대로 두었고, 저장해야 최신 후기가 이 내용으로 바뀌어요.',
      })
    } else {
      showEditor(null, {
        draft,
        notice: kind === 'update'
          ? '수정하려던 후기가 이미 삭제되어 있었어요. 작성하던 내용은 그대로 두었으니 새 후기로 등록할 수 있어요.'
          : '내 후기를 다시 확인했지만 찾지 못했어요. 작성하던 내용은 그대로 두었으니 다시 등록해 주세요.',
      })
    }
  }

  async function changeReview(kind, action, message, draft = null) {
    if (lock.current) return
    lock.current = true
    setBusy(true)
    setError('')
    setAnnouncement('')
    try {
      const result = await action()
      onChanged(result)
      closeEditor()
      setPage(1)
      list.reload()
      setAnnouncement(message)
    } catch (failure) {
      if (failure.status === 401) onUnauthorized()
      else if ((failure.status === 409 && kind === 'create') || failure.status === 404) await recover(failure, kind, draft)
      else setError(failure.message)
    } finally {
      lock.current = false
      setBusy(false)
    }
  }

  function closeEditor() {
    draftRef.current = null
    setEditor(null)
  }

  function openEditor(review) {
    setError('')
    setAnnouncement('')
    showEditor(review)
  }

  function removeReview() {
    if (!myReview || lock.current || !window.confirm('내 후기를 삭제할까요?')) return
    changeReview('delete', () => restaurantApi.deleteReview(id, myReview.review_id), '후기를 삭제했어요.')
  }

  function saveReview(payload) {
    const target = editor.review
    changeReview(
      target ? 'update' : 'create',
      () => restaurantApi.saveReview(id, target?.review_id, payload),
      target ? '후기를 수정했어요.' : '후기를 등록했어요.',
      payload,
    )
  }

  const total = list.data?.total
  return <section className="restaurant-panel restaurant-review-panel" aria-labelledby="restaurant-reviews-title">
    <div className="restaurant-section-heading">
      <h2 id="restaurant-reviews-title">수강생 후기{total != null && <span className="restaurant-section-count">{total.toLocaleString('ko-KR')}</span>}</h2>
      {!editor && <div className="restaurant-review-actions">
        <button className="restaurant-button restaurant-primary" type="button" onClick={() => openEditor(myReview)} disabled={busy}>
          {myReview ? '내 후기 수정' : '후기 작성'}
        </button>
        {myReview && <button className="restaurant-button" type="button" onClick={removeReview} disabled={busy}>내 후기 삭제</button>}
      </div>}
    </div>
    {editor?.notice && <div className="restaurant-conflict" role="alert">
      <p>{editor.notice}</p>
      {editor.review && editor.draft && <>
        <p className="restaurant-conflict-current">
          현재 저장된 내 후기: <span aria-hidden="true">★</span> {editor.review.rating}점 · {editor.review.content}
        </p>
        <button className="restaurant-button" type="button" disabled={busy} onClick={() => showEditor(editor.review)}>
          저장된 후기 내용으로 바꾸기
        </button>
      </>}
    </div>}
    {editor && <ReviewEditor key={editor.key} review={editor.review} draft={editor.draft} busy={busy}
      onCancel={() => { closeEditor(); setError('') }} onSave={saveReview} onDraftChange={trackDraft} />}
    {error && <p className="restaurant-error" role="alert">{error}</p>}
    {announcement && <p className="restaurant-announcement" role="status">{announcement}</p>}
    {!list.data || list.error ? <RestaurantStatus {...list} onRetry={list.reload} /> : <>
      {list.data.items.length ? <ul className="restaurant-reviews">
        {list.data.items.map((review) => <li key={review.review_id}>
          <div className="restaurant-review-author">
            <ReviewAvatar key={review.author_avatar_url ?? 'none'} review={review} />
            <div className="restaurant-review-byline">
              <strong>{review.author_name}</strong>{review.is_owner && <span className="restaurant-review-mine">내 후기</span>}
              <time dateTime={review.created_at}>
                {formatBoardDate(review.created_at)}{review.updated_at && review.updated_at !== review.created_at ? ' · 수정됨' : ''}
              </time>
            </div>
            <span className="restaurant-review-score" aria-label={`${review.rating}점`}><span aria-hidden="true">★</span> {review.rating}</span>
          </div>
          <p>{review.content}</p>
        </li>)}
      </ul> : <div className="restaurant-empty" role="status">
        <strong>아직 수강생 후기가 없어요</strong>
        <p>다녀온 적이 있다면 첫 후기를 남겨 다른 수강생에게 알려 주세요.</p>
      </div>}
      <RestaurantPagination page={page} total={list.data.total} pageSize={PAGE_SIZE} onChange={setPage} label="후기 목록 페이지" />
    </>}
  </section>
}
