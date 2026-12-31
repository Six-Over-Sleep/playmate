import PliSpot from '../event/PliSpot'
import { useCallback, useEffect, useRef, useState } from 'react'
import { useLocation, useNavigate } from 'react-router-dom'
import ReactMarkdown from 'react-markdown'
import QuizStudy from './QuizStudy'
import BookmarkButton from './BookmarkButton'
import { quizApi } from './quizApi'
import './quiz.css'

import GamePage from '../game/GamePage'

import {
  STUDY_TABS,
  GAME_TABS,
  getGrowthView,
  getGrowthUrl,
} from './growthNavigation'
import GamePlayPage from '../game/GamePlayPage'

const NAMES = { python:'Python 3.12', frontend:'Frontend', sqlite3:'SQLite3', linux:'Linux', ai:'AI', cs_devops:'CS & DevOps' }
const difficulty = q => `pq-difficulty pq-difficulty-${({상:'high',중:'medium',하:'low'})[q.difficulty] || 'unknown'}`
const rate = v => v == null ? '—' : `${v}%`


function useBookmarks(enabled) {
  const [ids,setIds] = useState(new Set())
  const [pending,setPending] = useState(new Set())
  const [ready,setReady] = useState(false)
  const [error,setError] = useState('')
  const [revision,setRevision] = useState(0)
  const locks = useRef(new Set())
  const reload = useCallback(() => { setReady(false); setError(''); setRevision(n=>n+1) },[])
  useEffect(() => {
    if (!enabled) return

    setReady(false)
    setError('')

    const controller = new AbortController()

    quizApi('/quiz/scraps/ids', {
      signal: controller.signal,
    })
      .then(data => {
        if (!controller.signal.aborted) {
          setIds(new Set(data.question_ids))
          setReady(true)
        }
      })
      .catch(error => {
        if (!controller.signal.aborted) {
          setError(error.message)
        }
      })

    return () => controller.abort()
  }, [enabled, revision])
  const toggle = async id => {
    if (!ready || locks.current.has(id)) return
    locks.current.add(id); setPending(new Set(locks.current)); setError('')
    try {
      const data = await quizApi(`/quiz/scraps/${encodeURIComponent(id)}`,{method:ids.has(id)?'DELETE':'PUT'})
      setIds(old=>{const next=new Set(old); data.saved?next.add(id):next.delete(id); return next})
    } catch(e) { setError(e.message) }
    finally {locks.current.delete(id); setPending(new Set(locks.current))}
  }
  return {ids,pending,ready,error,reload,toggle}
}

function useData(path, revision=0) {
  const [state,setState] = useState({data:null,error:'',loading:true})
  useEffect(()=>{
    const controller = new AbortController()
    setState({data:null,error:'',loading:true})
    quizApi(path,{signal:controller.signal}).then(data=>{if(!controller.signal.aborted)setState({data,error:'',loading:false})})
      .catch(e=>{if(!controller.signal.aborted)setState({data:null,error:e.message,loading:false})})
    return ()=>controller.abort()
  },[path,revision])
  return state
}

function DataState({state,retry}) {
  if (state.loading) return <p role="status">불러오는 중...</p>
  if (state.error) return <div className="pq-error" role="alert">{state.error} <button type="button" onClick={retry}>다시 조회</button></div>
  return null
}

function Summary({items}) {
  return <div className="pq-result-grid pq-growth-summary">{items.map(([label,value])=><div key={label}><small>{label}</small><strong>{value}</strong></div>)}</div>
}

function WrongNotes({start,busy}) {
  const [reload,setReload]=useState(0)
  const state=useData('/quiz/wrong-notes',reload)
  const d=state.data
  return <section className="pq-panel" aria-label="오답노트"><header className="pq-heading"><h1>오답노트</h1><p>틀렸던 문제를 다시 풀어보세요. 복습은 XP를 지급하지 않습니다.</p></header>
    <DataState state={state} retry={()=>setReload(n=>n+1)}/>{d && <>
      <Summary items={[["전체 오답",`${d.total}문항`],["복습 필요",`${d.pending}문항`],["복습 완료",`${d.mastered}문항`]]}/>
      <div className="pq-between"><h2>카테고리별 오답</h2><button className="pq-primary" disabled={busy||!d.pending} onClick={()=>start('wrong',null)}>전체 오답 복습하기</button></div>
      <div className="pq-grid pli-grid-anchor"><PliSpot spot="study-wrong" placement="wrong" />{d.items.map(c=><article className="pq-card pq-category" key={c.category_code}><h2>{c.category_name}</h2><div className="pq-between"><span>복습 필요</span><strong>{c.pending}문항</strong></div><small>전체 {c.total} · 완료 {c.mastered}</small><progress max={Math.max(1,c.total)} value={c.mastered} aria-label={`${c.category_name} 복습 완료`}/><button type="button" className="pq-primary" disabled={busy||!c.pending} onClick={()=>start('wrong',c.category_code)}>다시 풀기 ({Math.min(20,c.pending)}문항)</button></article>)}</div>
      {!d.pending&&<p className="pq-card">복습할 오답이 없습니다. 학습실에서 틀린 문제는 자동으로 모입니다.</p>}
    </>}
  </section>
}

function SavedQuestions({start,busy,bookmarks}) {
  const [category,setCategory]=useState('')
  const [page,setPage]=useState(1)
  const [reload,setReload]=useState(0)
  const [revision,setRevision]=useState(0)
  const oldIds=useRef(bookmarks.ids)
  useEffect(()=>{if(oldIds.current!==bookmarks.ids){oldIds.current=bookmarks.ids;setRevision(n=>n+1)}},[bookmarks.ids])
  const state=useData(`/quiz/scraps?page=${page}${category?`&category_code=${encodeURIComponent(category)}`:''}`,`${reload}:${revision}`)
  const d=state.data
  useEffect(()=>{if(d&&page>1&&d.items.length===0)setPage(p=>p-1)},[d,page])
  return <section className="pq-panel" aria-label="저장 문제"><header className="pq-heading"><h1>저장 문제</h1><p>학습실에서 북마크한 문제를 언제든 복습할 수 있어요. 복습 XP는 지급되지 않습니다.</p></header>
    <div className="pq-between"><label>카테고리 <select className="pq-select" value={category} onChange={e=>{setCategory(e.target.value);setPage(1)}}><option value="">전체</option>{Object.entries(NAMES).map(([k,v])=><option key={k} value={k}>{v}</option>)}</select></label><button className="pq-primary" disabled={busy||!d?.total} onClick={()=>start('saved',category||null)}>저장 문제 복습 (최대 20문항)</button></div>
    <DataState state={state} retry={()=>setReload(n=>n+1)}/>{d&&<><small>총 {d.total}문항</small>{!d.total&&<p className="pq-card">저장된 문제가 없습니다.</p>}{d.items.map(q=><article className="pq-card" key={q.question_id}><div className="pq-question-header"><strong>{q.category_name}</strong><span className="pq-question-actions"><span className={difficulty(q)}>난이도: {q.difficulty}</span><BookmarkButton questionId={q.question_id} bookmarks={bookmarks}/></span></div><div className="pq-question"><ReactMarkdown>{q.question_text}</ReactMarkdown></div><div className="pq-between"><small>{new Date(q.created_at).toLocaleDateString('ko-KR',{timeZone:'Asia/Seoul'})} 저장</small><button disabled={busy} onClick={()=>start('saved',q.category_code,q.question_id)}>다시 풀기</button></div></article>)}<div className="pq-between"><button disabled={page===1} onClick={()=>setPage(p=>p-1)}>이전 목록</button><span>{page} / {Math.max(1,Math.ceil(d.total/d.page_size))}</span><button disabled={page*d.page_size>=d.total} onClick={()=>setPage(p=>p+1)}>다음 목록</button></div></>}
  </section>
}

function LearningStats({openWrong}) {
  const [days,setDays]=useState(0)
  const [reload,setReload]=useState(0)
  const state=useData(`/quiz/stats?days=${days}`,reload)
  const d=state.data
  const worst=d?.categories.filter(c=>c.answered>0).sort((a,b)=>a.accuracy-b.accuracy)[0]
  const peak=Math.max(1,...(d?.daily||[]).map(r=>r.answered))
  return <section className="pq-panel" aria-label="학습 통계"><header className="pq-heading"><div className="pq-between"><h1 className="pli-title-anchor">나의 학습 통계<PliSpot spot="study-stats" placement="stats" /></h1><select className="pq-select" aria-label="조회 기간" value={days} onChange={e=>setDays(Number(e.target.value))}><option value={0}>전체 기간</option><option value={7}>최근 7일</option><option value={30}>최근 30일</option></select></div><p>제출 완료한 일반 학습 기준 · 복습 기록은 통계와 XP에서 제외합니다.</p></header>
    <DataState state={state} retry={()=>setReload(n=>n+1)}/>{d&&<><div className="pq-stat-four">{[['푼 문제',`${d.summary.answered}문항`],['맞힌 문제',`${d.summary.correct}문항`],['정답률',rate(d.summary.accuracy)],['학습 XP',`${d.summary.xp} XP`]].map(([k,v])=><article className="pq-card pq-stat" key={k}><small>{k}</small><strong>{v}</strong></article>)}</div>
      <article className="pq-card"><h2>카테고리별 학습 현황</h2><div className="pq-table-scroll"><table className="pq-stats-table"><thead><tr>{['카테고리','풀이','정답','오답','정답률','획득 XP'].map(x=><th key={x} scope="col">{x}</th>)}</tr></thead><tbody>{d.categories.map(c=><tr key={c.category_code}><th scope="row">{c.category_name}</th><td>{c.answered}</td><td>{c.correct}</td><td>{c.incorrect}</td><td>{rate(c.accuracy)}</td><td>{c.xp}</td></tr>)}</tbody></table></div></article>
      <article className="pq-card"><h2>카테고리별 정답률</h2>{d.categories.map(c=><div className="pq-stat-row" key={c.category_code}><div className="pq-between"><strong>{c.category_name}</strong><span>{rate(c.accuracy)}</span></div><progress max={100} value={c.accuracy??0} aria-label={`${c.category_name} 정답률 ${rate(c.accuracy)}`}/></div>)}</article>
      <article className="pq-card"><h2>최근 7일 학습량 및 정답률</h2><small>한국 시간 기준 · 기간 필터와 무관하게 최근 7일 표시</small><div className="pq-daily-chart">{d.daily.map(r=><div className="pq-daily-column" key={r.day}><small>{rate(r.accuracy)}</small><div className="pq-daily-bars" aria-label={`${r.day} 풀이 ${r.answered}, 정답 ${r.correct}`}><div className="pq-daily-total" style={{height:`${r.answered/peak*100}%`}}><div className="pq-daily-correct" style={{height:`${r.answered?r.correct/r.answered*100:0}%`}}/></div></div><strong>{r.answered}</strong><small>{r.day.slice(5).replace('-','/')}</small></div>)}</div><small>연한 파랑: 전체 풀이 · 진한 파랑: 정답</small></article>
      {worst&&worst.accuracy<100&&<article className="pq-card"><h2>집중 복습 추천</h2><p>{worst.category_name} 정답률이 {rate(worst.accuracy)}로 가장 낮아요. 오답노트에서 복습해 보세요.</p><button onClick={openWrong}>오답노트 바로가기</button></article>}
    </>}
  </section>
}

function ReviewSession({session,result,answers,setAnswers,busy,submit,back,bookmarks}) {
  const count=Object.keys(answers).length
  const title=session.mode==='wrong'?'오답노트 복습':'저장 문제 복습'
  return <section className="pq-panel pq-session-active" aria-label={title}>
    <div className="pq-session-heading pq-card"><div className="pq-between"><div><small>{title}</small><h2>{NAMES[session.category_code]||'전체 카테고리'}</h2></div><button disabled={busy} onClick={back}>목록으로</button></div>{result?<><Summary items={[["복습 점수",`${result.score}점`],["정답",`${result.correct_count}/${result.total_questions}`],["획득 XP","0 XP"]]}/><small>복습 결과가 오답노트에 반영되었습니다.</small></>:<><div className="pq-between"><span>복습 진행률</span><strong>{count}/{session.total_questions} 응답</strong></div><progress max={session.total_questions} value={count}/></>}</div>
    {(result?.questions||session.questions).map(q=><article className="pq-card pq-question-card" key={q.question_id}><div className="pq-question-header"><span className="pq-question-number">문제 {String(q.question_order).padStart(2,'0')}{result&&<span className={q.is_correct?' pq-correct':' pq-incorrect'}> · {q.is_correct?'정답':'오답'}</span>}</span><span className="pq-question-actions"><span className={difficulty(q)}>난이도: {q.difficulty}</span><BookmarkButton questionId={q.question_id} bookmarks={bookmarks}/></span></div><div className="pq-between"><small>{NAMES[q.category_code]||q.category_code}</small>{session.mode==='wrong'&&q.wrong_count>0&&<small className="pq-incorrect">누적 오답 {q.wrong_count}회{q.last_wrong_at?` · 최근 오답 ${new Date(q.last_wrong_at).toLocaleDateString('ko-KR',{timeZone:'Asia/Seoul'})}`:''}</small>}</div><div className="pq-question"><ReactMarkdown>{q.question_text}</ReactMarkdown></div>{result?<><div className="pq-answer">내 답: {q[`option_${q.selected_answer}`]}</div><div className="pq-answer">정답: {q[`option_${q.correct_answer}`]}</div><div className="pq-question"><ReactMarkdown>{q.explanation||''}</ReactMarkdown></div></>:[1,2,3,4].map(i=><label className={`pq-option${answers[q.question_id]===i?' pq-selected':''}`} key={i}><input type="radio" name={`review-${q.question_id}`} disabled={busy} checked={answers[q.question_id]===i} onChange={()=>setAnswers(a=>({...a,[q.question_id]:i}))}/><span className="pq-option-number">{i}</span><span className="pq-option-text">{q[`option_${i}`]}</span></label>)}</article>)}
    <div className="pq-card pq-submit-card">{result?<button className="pq-primary" disabled={busy} onClick={back}>복습 목록으로 돌아가기</button>:<><small>모든 문항에 응답 후 제출할 수 있습니다. XP는 지급되지 않습니다.</small><button className="pq-primary" disabled={busy||count!==session.total_questions} onClick={submit}>{busy?'처리 중...':`복습 답안 제출 (${count}/${session.total_questions})`}</button></>}</div>
  </section>
}


export default function GrowthPage() {
  const location = useLocation()
  const navigate = useNavigate()

  const { section, tab, gameId } = getGrowthView(
    location.pathname,
    location.search,
  )

  const isStudy = section === 'study'
  const bookmarks = useBookmarks(isStudy)

  const [review, setReview] = useState(null)
  const [answers, setAnswers] = useState({})
  const [result, setResult] = useState(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  const [studyActivity, setStudyActivity] = useState({
    active: false,
    busy: false,
  })

  const pending = useRef(false)

  const navigationBusy = busy || studyActivity.busy

  const onActivityChange = useCallback((active, busy) => {
    setStudyActivity({ active, busy })
  }, [])

  const clear = () => {
    setReview(null)
    setAnswers({})
    setResult(null)
    setError('')
    window.scrollTo(0, 0)
  }

  // 학습 및 게임 화면 전환
  function changeView(nextSection, nextTab) {
    if (
      navigationBusy ||
      (
        nextSection === section &&
        nextTab === tab &&
        !gameId
      )
    ) {
      return
    }

    // 진행 중인 학습 및 복습 세션 보호
    if (
      isStudy &&
      (studyActivity.active || (review && !result)) &&
      !window.confirm(
        '현재 풀이를 종료할까요? 제출하지 않은 답안은 저장되지 않습니다.',
      )
    ) {
      return
    }

    clear()

    setStudyActivity({
      active: false,
      busy: false,
    })

    navigate(getGrowthUrl(nextSection, nextTab))
  }

  function changeSection(nextSection) {
    if (section === nextSection && nextSection === 'study') return

    changeView(
      nextSection,
      nextSection === 'study' ? 'study' : 'list',
    )
  }

  function changeTab(id) {
    changeView(section, id)
  }

  // URL 변경 시 이전 복습 상태 초기화
  useEffect(() => {
    setReview(null)
    setAnswers({})
    setResult(null)
    setError('')
  }, [section, tab])

  // 중복 요청 방지
  async function run(fn) {
    if (pending.current) return

    pending.current = true
    setBusy(true)
    setError('')

    try {
      await fn()
    } catch (error) {
      setError(error.message)
    } finally {
      pending.current = false
      setBusy(false)
    }
  }

  function start(mode, category_code, question_id = null) {
    run(async () => {
      const data = await quizApi('/quiz/reviews', {
        method: 'POST',
        body: {
          mode,
          category_code,
          question_id,
        },
      })

      setReview(data)
      setAnswers({})
      setResult(null)

      window.scrollTo(0, 0)
    })
  }

  function submit() {
    if (
      !review ||
      review.questions.some(
        q => ![1, 2, 3, 4].includes(answers[q.question_id]),
      )
    ) {
      return
    }

    run(async () => {
      const data = await quizApi(
        `/quiz/reviews/${review.review_id}/submit`,
        {
          method: 'POST',
          body: {
            answers: review.questions.map(q => ({
              question_id: q.question_id,
              selected_answer: answers[q.question_id],
            })),
          },
        },
      )

      setResult(data)
      window.scrollTo(0, 0)
    })
  }

  function back() {
    if (
      !busy &&
      (
        !review ||
        result ||
        window.confirm(
          '복습을 종료할까요? 제출하지 않은 답안은 저장되지 않습니다.',
        )
      )
    ) {
      clear()
    }
  }

  return (
    <div className="pq-growth">

      {/* 성장 페이지 제목 */}
      <header className="pq-growth-title">
        <h1>성장</h1>
        <p>
          학습하고 경쟁하며 나의 개발 역량을 성장시켜 보세요.
        </p>
      </header>

      {/* 학습 / 게임 상위 메뉴 */}
      <nav
        className="pq-growth-tabs pq-growth-main-tabs"
        aria-label="성장 메뉴"
      >
        {[
          ['study', '학습'],
          ['game', '게임'],
        ].map(([id, label]) => (
          <button
            type="button"
            key={id}
            aria-current={section === id ? 'page' : undefined}
            disabled={navigationBusy}
            onClick={() => changeSection(id)}
          >
            {label}
          </button>
        ))}
      </nav>

      {/* 상위 메뉴에 따른 하위 메뉴 */}
      <nav
        className={
          `pq-growth-tabs${isStudy ? '' : ' pq-growth-game-tabs'}`
        }
        aria-label={isStudy ? '학습 메뉴' : '게임 메뉴'}
      >
        {(isStudy ? STUDY_TABS : GAME_TABS).map(([id, label]) => (
          <button
            type="button"
            key={id}
            aria-current={tab === id ? 'page' : undefined}
            disabled={navigationBusy}
            onClick={() => changeTab(id)}
          >
            {label}
          </button>
        ))}
      </nav>

      {/* 학습 영역 */}
      {isStudy ? (
        <>
          {bookmarks.error && (
            <div className="pq-error" role="alert">
              저장 문제: {bookmarks.error}

              <button onClick={bookmarks.reload}>
                다시 조회
              </button>
            </div>
          )}

          {error && (
            <div className="pq-error" role="alert">
              {error}
            </div>
          )}

          {tab === 'study' && (
            <QuizStudy
              bookmarks={bookmarks}
              onActivityChange={onActivityChange}
            />
          )}

          {tab === 'wrong' && (
            !review ? (
              <WrongNotes start={start} busy={busy} />
            ) : (
              review.mode === 'wrong' && (
                <ReviewSession
                  session={review}
                  {...{
                    result,
                    answers,
                    setAnswers,
                    busy,
                    submit,
                    back,
                    bookmarks,
                  }}
                />
              )
            )
          )}

          {tab === 'saved' && (
            !review ? (
              <SavedQuestions
                {...{ start, busy, bookmarks }}
              />
            ) : (
              review.mode === 'saved' && (
                <ReviewSession
                  session={review}
                  {...{
                    result,
                    answers,
                    setAnswers,
                    busy,
                    submit,
                    back,
                    bookmarks,
                  }}
                />
              )
            )
          )}

          {tab === 'stats' && (
            <LearningStats
              openWrong={() => changeTab('wrong')}
            />
          )}
        </>
      ) : gameId ? (
        <GamePlayPage gameId={gameId} />
      ) : (
        <GamePage tab={tab} />
      )}
    </div>
  )
}
