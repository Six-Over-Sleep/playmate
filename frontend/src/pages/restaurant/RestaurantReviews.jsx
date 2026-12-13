import { useCallback, useEffect, useId, useRef, useState } from 'react'
import DefaultAvatar from '../../components/board/DefaultAvatar'
import { RestaurantPagination, RestaurantStatus } from '../../components/restaurant/RestaurantUI'
import { useRestaurantQuery, useRestaurantSession } from '../../components/restaurant/RestaurantSession'
import { restaurantApi } from '../../services/restaurantApi'
import { formatBoardDate } from '../../utils/board'

const PAGE_SIZE = 10
const MAX_LENGTH = 500

function ReviewEditor({ review, busy, onSave, onCancel }) {
  const [rating, setRating] = useState(review?.rating ?? 0)
  const [content, setContent] = useState(review?.content ?? '')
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
    <textarea id={`${id}-content`} value={content} onChange={(event) => setContent(event.target.value)} rows={4} disabled={busy} />
    <div className="restaurant-editor-actions">
      <span className={length > MAX_LENGTH ? 'restaurant-error' : ''}>{length} / {MAX_LENGTH}자</span>
      <button className="restaurant-button" type="button" onClick={onCancel} disabled={busy}>취소</button>
      <button className="restaurant-button restaurant-primary" type="submit" disabled={busy || !rating || !length || length > MAX_LENGTH}>
        {busy ? '저장 중…' : review ? '수정 저장' : '후기 등록'}
      </button>
    </div>
  </form>
}

export default function RestaurantReviews({ restaurant, onChanged }) {
  const id = restaurant.restaurant_id
  const { onUnauthorized } = useRestaurantSession()
  const [page, setPage] = useState(1)
  const [editor, setEditor] = useState(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [announcement, setAnnouncement] = useState('')
  const lock = useRef(false)
  const list = useRestaurantQuery(useCallback(
    (signal) => restaurantApi.reviews(id, { page, page_size: PAGE_SIZE }, signal),
    [id, page],
  ))
  const myReview = restaurant.my_review
  const lastPage = list.data ? Math.max(1, Math.ceil(list.data.total / PAGE_SIZE)) : null
  useEffect(() => {
    if (lastPage != null && page > lastPage) setPage(lastPage)
  }, [lastPage, page])

  async function changeReview(action, message) {
    if (lock.current) return
    lock.current = true
    setBusy(true)
    setError('')
    setAnnouncement('')
    try {
      const result = await action()
      onChanged(result)
      setEditor(null)
      setPage(1)
      list.reload()
      setAnnouncement(message)
    } catch (failure) {
      if (failure.status === 401) onUnauthorized()
      else setError(failure.message)
    } finally {
      lock.current = false
      setBusy(false)
    }
  }

  function openEditor(review) {
    setError('')
    setEditor({ review })
  }

  function removeReview() {
    if (!myReview || lock.current || !window.confirm('내 후기를 삭제할까요?')) return
    changeReview(() => restaurantApi.deleteReview(id, myReview.review_id), '후기를 삭제했어요.')
  }

  return <section className="restaurant-panel" aria-labelledby="restaurant-reviews-title">
    <div className="restaurant-section-heading">
      <h2 id="restaurant-reviews-title">수강생 후기</h2>
      {!editor && <div className="restaurant-review-actions">
        <button className="restaurant-button restaurant-primary" type="button" onClick={() => openEditor(myReview)} disabled={busy}>
          {myReview ? '내 후기 수정' : '후기 작성'}
        </button>
        {myReview && <button className="restaurant-button" type="button" onClick={removeReview} disabled={busy}>내 후기 삭제</button>}
      </div>}
    </div>
    {editor && <ReviewEditor review={editor.review} busy={busy} onCancel={() => { setEditor(null); setError('') }} onSave={(payload) => {
      changeReview(() => restaurantApi.saveReview(id, editor.review?.review_id, payload), editor.review ? '후기를 수정했어요.' : '후기를 등록했어요.')
    }} />}
    {error && <p className="restaurant-error" role="alert">{error}</p>}
    {announcement && <p className="restaurant-announcement" role="status">{announcement}</p>}
    {!list.data || list.error ? <RestaurantStatus {...list} onRetry={list.reload} /> : <>
      {list.data.items.length ? <ul className="restaurant-reviews">
        {list.data.items.map((review) => <li key={review.review_id}>
          <div className="restaurant-review-author">
            {review.author_avatar_url
              ? <img src={review.author_avatar_url} alt="" width="36" height="36" />
              : <DefaultAvatar seed={review.author_name} />}
            <div><strong>{review.author_name}</strong> {review.is_owner && <span>· 내 후기</span>}
              <time dateTime={review.created_at}>{formatBoardDate(review.created_at)}</time>
            </div>
            <span className="restaurant-review-score" aria-label={`${review.rating}점`}><span aria-hidden="true">★</span> {review.rating}</span>
          </div>
          <p>{review.content}</p>
        </li>)}
      </ul> : <RestaurantStatus>아직 수강생 후기가 없어요.</RestaurantStatus>}
      <RestaurantPagination page={page} total={list.data.total} pageSize={PAGE_SIZE} onChange={setPage} label="후기 목록 페이지" />
    </>}
  </section>
}
