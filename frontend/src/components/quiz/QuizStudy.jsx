import { useEffect, useRef, useState } from 'react'
import ReactMarkdown from 'react-markdown'
import { useSearchParams } from 'react-router-dom'
import { getStudyCategory } from './growthNavigation'
import { quizApi } from './quizApi'
import { getMyLevel } from '../../services/mypageApi'
import { notifyMyLevelUpdated } from '../../utils/levelEvents'
import BookmarkButton from './BookmarkButton'
import './quiz.css'

export default function QuizStudy({ bookmarks, onActivityChange } = {}) {
  const [searchParams, setSearchParams] = useSearchParams()
  const requestedCategory = getStudyCategory(searchParams.toString())

  const [categories, setCategories] = useState([])
  const [loading, setLoading] = useState(true)
  const [reload, setReload] = useState(0)
  const [session, setSession] = useState(null)
  const [answers, setAnswers] = useState({})
  const [result, setResult] = useState(null)
  const [error, setError] = useState('')
  const [refreshError, setRefreshError] = useState('')
  const [busy, setBusy] = useState(false)
  const pending = useRef(false)

  useEffect(() => {
    onActivityChange?.(Boolean(session && !result), busy)
    return () => onActivityChange?.(false, false)
  }, [session, result, busy, onActivityChange])

  useEffect(() => {
    const controller = new AbortController()
    setLoading(true)
    setError('')
    quizApi('/quiz/categories', { signal: controller.signal })
      .then(data => { if (!controller.signal.aborted) setCategories(data.items) })
      .catch(e => { if (!controller.signal.aborted) setError(e.message) })
      .finally(() => { if (!controller.signal.aborted) setLoading(false) })
    return () => controller.abort()
  }, [reload])

  async function run(fn) {
    if (pending.current) return
    pending.current = true
    setBusy(true)
    setError('')
    try { await fn() }
    catch (e) { setError(e.message) }
    finally { pending.current = false; setBusy(false) }
  }

  function start(code) {
    run(async () => {
      const data = await quizApi('/quiz/sessions', { method: 'POST', body: { category_code: code } })
      setSession(data)
      setAnswers({})
      setResult(null)
      setRefreshError('')
      window.scrollTo(0, 0)
    })
  }

  function submit() {
    if (!session || session.questions.some(q => ![1, 2, 3, 4].includes(answers[q.question_id]))) return
    run(async () => {
      const data = await quizApi(`/quiz/sessions/${session.session_id}/submit`, {
        method: 'POST',
        body: { answers: session.questions.map(q => ({ question_id: q.question_id, selected_answer: answers[q.question_id] })) },
      })
      setResult(data)
      setRefreshError('')
      window.scrollTo(0, 0)
      // 채점은 이미 완료되었으므로 후속 조회 실패를 제출 실패로 표시하지 않습니다.
      const updates = await Promise.allSettled([
        quizApi('/quiz/categories').then(data => setCategories(data.items)),
        getMyLevel().then(notifyMyLevelUpdated),
      ])
      if (updates.some(item => item.status === 'rejected')) setRefreshError('XP 현황 새로고침에 실패했습니다. 카테고리로 돌아가거나 마이페이지에서 다시 확인해 주세요.')
    })
  }

  function back() {
    if (busy) return
    if (session && !result && !window.confirm('현재 응시를 종료할까요? 제출하지 않은 답안은 저장되지 않습니다.')) return
    setSession(null); setAnswers({}); setResult(null); setRefreshError(''); setReload(n => n + 1)
    window.scrollTo(0, 0)
  }

  const count = Object.keys(answers).length
  const category = categories.find(c => c.category_code === session?.category_code)
  const rule = categories[0]

  const selectedCategory = categories.find(
    item => item.category_code === requestedCategory
  )

  const visibleCategories = selectedCategory
    ? [selectedCategory]
    : categories

  function showAllCategories() {
    setSearchParams(previous => {
      const next = new URLSearchParams(previous)
      next.delete('category')
      return next
    }, { replace: true })
  }
  return (
    <section className={`pq-panel${session ? " pq-session-active" : ""}`} aria-label="학습실">
      <header className="pq-heading">
        <h1>학습실</h1>
        <p>{rule ? `정답당 ${rule.xp_per_correct} XP · 카테고리별 하루 최대 ${rule.daily_limit} XP` : '카테고리별 XP를 획득하며 학습하세요.'} · 20문항 모두 응답 후 제출</p>
      </header>
      {error && <div className="pq-error" role="alert">{error}{!session && <button type="button" onClick={() => setReload(n => n + 1)}>다시 조회</button>}</div>}
      {!session && (loading ? <p role="status">학습 카테고리를 불러오는 중...</p> : <>
        {!error && categories.length === 0 && <p>학습 가능한 카테고리가 없습니다.</p>}
        {selectedCategory && (
          <div className="pq-between">
            <strong>{selectedCategory.category_name}</strong>
            <button type="button" onClick={showAllCategories}>
              전체 카테고리 보기
            </button>
          </div>
        )}
        <div className="pq-grid">{visibleCategories.map(c => <article key={c.category_code} className="pq-card pq-category">
          <h2>{c.category_name}</h2>
          {c.description && <p>{c.description}</p>}
          <div className="pq-between"><span>오늘 획득 XP</span><strong>{c.today_xp} / {c.daily_limit} XP</strong></div>
          <progress max={Math.max(1, c.daily_limit)} value={Math.min(c.today_xp, c.daily_limit)} aria-label={`${c.category_name} 일일 XP`} />
          <small>{c.daily_remaining_xp === 0 ? '오늘 XP 한도 도달 · 추가 학습 가능' : `오늘 ${c.daily_remaining_xp} XP 추가 획득 가능`}</small>
          <button type="button" className="pq-primary" disabled={busy || !c.can_start} onClick={() => start(c.category_code)}>20문항 시작</button>
        </article>)}</div>
      </>)}
      {session && !result && <>
        <div className="pq-session-heading pq-card">
          <div className="pq-between"><div><small>학습 진행 중</small><h2>{category?.category_name || session.category_code}</h2></div><button type="button" disabled={busy} onClick={back}>카테고리 선택</button></div>
          <div className="pq-between pq-progress-label"><span>학습 진행률</span><strong>{count} / {session.total_questions} 응답</strong></div>
          <progress max={session.total_questions} value={count} aria-label="응답 진행률" />
        </div>
        {session.questions.map(q => <fieldset className="pq-card pq-question-card" key={q.question_id} disabled={busy}>
          <legend className="pq-sr-only">문제 {q.question_order}</legend>
          <div className="pq-question-header"><span className="pq-question-number">문제 {String(q.question_order).padStart(2, '0')}</span><span className="pq-question-actions"><span className={`pq-difficulty pq-difficulty-${({상: 'high', 중: 'medium', 하: 'low'})[q.difficulty] || 'unknown'}`}>난이도: {q.difficulty || '미분류'}</span>{bookmarks && <BookmarkButton questionId={q.question_id} bookmarks={bookmarks}/>}</span></div>
          <div className="pq-question"><ReactMarkdown>{q.question_text}</ReactMarkdown></div>
          {[1, 2, 3, 4].map(i => <label className={`pq-option${answers[q.question_id] === i ? ' pq-selected' : ''}`} key={i}>
            <input type="radio" name={q.question_id} checked={answers[q.question_id] === i} onChange={() => setAnswers(a => ({ ...a, [q.question_id]: i }))} />
            <span className="pq-option-number" aria-hidden="true">{i}</span><span className="pq-option-text">{q[`option_${i}`]}</span>
          </label>)}
        </fieldset>)}
        <div className="pq-card pq-submit-card"><p role="status">{count === session.total_questions ? '모든 문항에 응답했습니다. 답안을 제출해 주세요.' : `${session.total_questions - count}문항 남았습니다. 모든 문항에 응답하면 제출할 수 있습니다.`}</p><button type="button" className="pq-primary" disabled={busy || count !== session.total_questions} onClick={submit}>{busy ? '처리 중...' : `답안 제출 및 채점 (${count}/${session.total_questions})`}</button></div>
      </>}
      {result && <>
        <div className="pq-card pq-result-summary">
          <h2>학습 결과</h2>
          <div className="pq-result-grid"><div><small>학습 점수</small><strong>{result.score}점</strong></div><div><small>정답</small><strong>{result.correct_count}/{result.total_questions}</strong></div><div><small>획득 XP</small><strong>+{result.xp_earned} XP</strong></div></div>
          <p>{refreshError || (busy ? 'XP 현황 조회 중...' : `오늘 남은 XP: ${category?.daily_remaining_xp ?? '—'}`)}</p>
          <button type="button" disabled={busy} onClick={back}>카테고리 선택</button>
        </div>
        {result.questions.map(q => <article key={q.question_id} className="pq-card pq-review-card"><div className="pq-question-header"><strong className={q.is_correct ? 'pq-correct' : 'pq-incorrect'}>{q.question_order}. {q.is_correct ? '정답' : '오답'}</strong><span className="pq-question-actions"><span className={`pq-difficulty pq-difficulty-${({상: 'high', 중: 'medium', 하: 'low'})[q.difficulty] || 'unknown'}`}>난이도: {q.difficulty || '미분류'}</span>{bookmarks && <BookmarkButton questionId={q.question_id} bookmarks={bookmarks}/>}</span></div><div className="pq-question"><ReactMarkdown>{q.question_text}</ReactMarkdown></div><div className="pq-answer">내 답: {q[`option_${q.selected_answer}`]}</div><div className="pq-answer">정답: {q[`option_${q.correct_answer}`]}</div><div className="pq-question"><ReactMarkdown>{q.explanation || ''}</ReactMarkdown></div></article>)}
        <button type="button" className="pq-primary" disabled={busy} onClick={back}>다른 문제 풀기</button>
      </>}
    </section>
  )
}
