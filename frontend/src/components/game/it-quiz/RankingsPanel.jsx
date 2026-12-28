import {useEffect,useState} from 'react'
import {apiRequest} from '../../../services/apiClient'
import {createBattleApi,MODES} from './battleClient.mjs'

const api=createBattleApi(apiRequest)
const fmt=n=>n==null?'—':Number(n).toLocaleString('ko-KR')
const pct=n=>n==null?'—':fmt(n)+'%'

function Stat({label,value}){
  return <div><span>{label}</span><strong>{value}</strong></div>
}

export default function RankingsPanel({initialMode='medium',enabled=true}){
  const [open,setOpen]=useState(false)
  const [difficulty,setDifficulty]=useState(initialMode)
  const [reload,setReload]=useState(0)
  const [data,setData]=useState(null)
  const [loading,setLoading]=useState(false)
  const [error,setError]=useState('')

  useEffect(()=>{
    if(!open||!enabled)return undefined
    const controller=new AbortController()
    let active=true
    setLoading(true);setData(null);setError('')
    api.rankings(difficulty,20,controller.signal).then(
      result=>{if(active)setData(result)},
      e=>{if(active&&!controller.signal.aborted)setError(e?.status===401?'다시 로그인해 주세요.':e?.message||'랭킹을 불러오지 못했습니다.')},
    ).finally(()=>{if(active)setLoading(false)})
    return ()=>{active=false;controller.abort()}
  },[open,enabled,difficulty,reload])

  const current=data?.difficulty===difficulty?data:null
  const s=current?.stats
  return <div className="itb-rank-panel">
    <button className="itb-secondary itb-rank-toggle" type="button" disabled={!enabled} aria-expanded={open} onClick={()=>setOpen(v=>!v)}>
      {open?'랭킹 및 내 통계 닫기':'랭킹 및 내 통계 보기'}
    </button>
    {open&&<div className="itb-rank-content">
      <div className="itb-rank-head">
        <h2>IT BATTLE 랭킹</h2>
        <button type="button" className="itb-secondary" disabled={!enabled||loading} onClick={()=>setReload(n=>n+1)}>새로고침</button>
      </div>
      <div className="itb-rank-tabs" role="group" aria-label="랭킹 난이도">
        {Object.entries(MODES).map(([key,mode])=><button type="button" key={key} aria-pressed={difficulty===key}
          className={'itb-secondary '+(difficulty===key?'itb-rank-active':'')} disabled={!enabled}
          onClick={()=>{if(difficulty!==key){setData(null);setDifficulty(key)}}}>{mode.label}</button>)}
      </div>
      {!enabled&&<p role="status">랭킹 조회가 잠시 중단되었습니다.</p>}
      {enabled&&loading&&<p role="status">랭킹을 불러오는 중…</p>}
      {enabled&&error&&<div role="alert" className="itb-feedback itb-bad"><p>{error}</p><button type="button" className="itb-secondary" onClick={()=>setReload(n=>n+1)}>다시 시도</button></div>}
      {enabled&&current&&!current.available&&<p>게임이 공개되면 랭킹을 확인할 수 있습니다.</p>}
      {enabled&&current?.available&&<div className="itb-rank-results">
        <p className="itb-note">{current.scope==='practice'?'개발용 랭킹 · 정식 랭킹/XP 미반영':current.xp_enabled?'공식 IT Battle 랭킹 · 클리어 XP 정책 적용':'공식 IT Battle 랭킹 · XP 비활성화'} · {fmt(current.total_participants)}명 참여</p>
        <div className="itb-my-rank"><span>MY RANK</span><strong>{current.me?fmt(current.me.rank)+'위':'미등록'}</strong><small>{current.me?fmt(current.me.score)+'점':'승리 또는 패배로 경기를 완료하면 등록됩니다.'}</small></div>
        {s&&<>
          <h3>내 플레이 통계</h3>
          <div className="itb-stat-grid">
            <Stat label="최고 점수" value={s.best_score==null?'—':fmt(s.best_score)+'점'}/>
            <Stat label="플레이 횟수" value={fmt(s.played)+'회'}/>
            <Stat label="승리 / 패배" value={fmt(s.wins)+' / '+fmt(s.losses)}/>
            <Stat label="승률" value={pct(s.win_rate)}/>
            <Stat label="정답률" value={pct(s.accuracy)}/>
            <Stat label="최고 콤보" value={fmt(s.best_combo)}/>
          </div>
          <small className="itb-note">완료 경기 {fmt(s.completed)}회 · 기타 종료 {fmt(s.other_endings)}회 · 승률은 승리/패배 완료 경기 기준</small>
        </>}
        <h3>TOP 20</h3>
        {current.items.length===0?<p>아직 완료된 경기가 없습니다.</p>:<div className="itb-rank-table-wrap"><table className="itb-rank-table">
          <thead><tr><th scope="col">순위</th><th scope="col">플레이어</th><th scope="col">점수</th><th scope="col">콤보</th></tr></thead>
          <tbody>{current.items.map((r,i)=><tr key={i} className={r.is_me?'itb-rank-me':''}>
            <td>{fmt(r.rank)}</td><td>{r.nickname}{r.is_me&&' (나)'}</td><td>{fmt(r.score)}</td><td>{fmt(r.best_combo)}</td>
          </tr>)}</tbody>
        </table></div>}
        <small className="itb-note">난이도별 회원당 최고 점수 1개 · 동점 공동 순위 · 중도 종료와 문제 소진은 랭킹 제외</small>
      </div>}
    </div>}
  </div>
}
