import { useITBattle } from './useITBattle.js'
import { MAX_HP, QUESTION_MS, MODES, STAGE_COLORS, LEVEL_LABEL, RESULT_LABELS, isScoredFinal } from './battleClient.mjs'
import RankingsPanel from './RankingsPanel.jsx'
import { rewardMessage, rewardHelp } from './xpPresentation.mjs'
import './itBattle.css'

const fmt = n => Number(n ?? 0).toLocaleString('ko-KR')

function Meter({ name, value, max, enemy=false }) {
  return <div className={'itb-meter'+(enemy?' itb-enemy-meter':'')}>
    <div><span>{name}</span><strong>{value} / {max}</strong></div>
    <div className="itb-meter-track" role="progressbar" aria-label={name} aria-valuenow={value} aria-valuemin={0} aria-valuemax={max}>
      <div style={{width: (value/max*100)+'%'}} />
    </div>
  </div>
}

function Fighter({ enemy=false, stage=0, effect='', defeated=false }) {
  return <div aria-hidden="true" className={['itb-fighter',enemy?'itb-foe':'itb-hero',effect,defeated?'itb-fallen':''].join(' ')} style={enemy?{'--fighter-color':STAGE_COLORS[stage]}:undefined}>
    <div className="itb-shadow"/>
    <div className={'itb-sprite itb-sprite-'+(enemy?stage:'hero')}>
      <i className="itb-antenna"/><i className="itb-head"><b/><b/></i>
      <i className="itb-arm itb-arm-left"/><i className="itb-arm itb-arm-right"/>
      <i className="itb-torso"><b/></i><i className="itb-leg itb-leg-left"/><i className="itb-leg itb-leg-right"/>
    </div>
  </div>
}
function RequestError({error,retryable,busy,retry,refresh}) {
  if(!error)return null
  return <div className="itb-feedback itb-bad" role="alert">
    <strong>요청을 완료하지 못했습니다.</strong>
    <p>{error}</p>
    {retryable&&<p>처리 여부가 불확실하면 같은 요청을 재시도해 주세요. 서버가 중복 채점을 방지합니다.</p>}
    <div className="itb-action-row">
      {retryable&&<button type="button" className="itb-secondary" disabled={busy} onClick={retry}>요청 재시도</button>}
      <button type="button" className="itb-secondary" disabled={busy} onClick={refresh}>서버 상태 다시 확인</button>
    </div>
  </div>
}

function Records({records,recordsError,recordsLoading,loadRecords,disabled}) {
  return <div className="itb-records">
    <button type="button" className="itb-secondary" disabled={disabled||recordsLoading} onClick={loadRecords}>{recordsLoading?'기록 불러오는 중…':records?'내 플레이 기록 새로고침':'내 플레이 기록'}</button>
    {recordsError&&<p role="alert">{recordsError}</p>}
    {records&&<div aria-live="polite">
      {records.length===0?<p>저장된 플레이 기록이 없습니다.</p>:<ul>
        {records.map(r=><li key={r.match_id}>
          <span><b>{RESULT_LABELS[r.status]||r.status}</b><small>{MODES[r.mode]?.label} · 클리어 {r.cleared}/5 · 최고 콤보 {r.best_combo}</small></span>
          <strong>{fmt(r.score)}점{r.xp_status==='AWARDED'&&r.xp_awarded>0&&<small className="itb-xp-record">+{fmt(r.xp_awarded)} XP</small>}</strong>
        </li>)}
      </ul>}
    </div>}
  </div>
}

export default function ITBattle() {
  const game=useITBattle()
  const {mode,setMode,config,battle,loading,busy,error,retryable,ms,showFinal,setShowFinal,start,answer,next,abandon,refresh,retry,reset}=game
  const blocked=loading||busy||retryable
  const live=battle?.phase==='question'
  const finalFeedback=isScoredFinal(battle)&&!showFinal
  const errorPanel=<RequestError error={error} retryable={retryable} busy={loading||busy} retry={retry} refresh={refresh}/>

  if(!battle)return <section className="itb-shell">
    <div className="itb-setup">
      <div className="itb-kicker">PLAYMATE / GAME ZONE</div>
      <div className="itb-title"><h1>IT BATTLE</h1><span>{config?.rank_scope==='official'?'공식 랭킹':config?.rank_scope==='practice'?'개발용 랭킹':'랭킹 미반영'}</span></div>
      <p>IT 지식을 무기로 5단계 바이러스 몬스터를 물리치세요.</p>
      <div className="itb-preview"><Fighter/><strong>VS</strong><Fighter enemy stage={4}/></div>
      <h2>난이도 선택</h2>
      <div className="itb-mode-grid" role="group" aria-label="난이도">
        {Object.entries(MODES).map(([key,m])=><button key={key} type="button" disabled={blocked} className={'itb-mode '+(mode===key?'itb-mode-active':'')} aria-pressed={mode===key} onClick={()=>setMode(key)}>
          <strong>{m.label}</strong><span>점수 ×{m.multiplier}</span><small>{key==='easy'?'기초 상식 중심':key==='medium'?'다양한 IT 상식':'심화 개념 중심'}</small>{config?.xp_policy?.awards?.[key]!=null&&<span className="itb-xp-mode">첫 클리어 +{config.xp_policy.awards[key]} XP{!config.xp_enabled?' (공식 경기)':''}</span>}
        </button>)}
      </div>
      <p className="itb-help">문제당 15초 · 3연속 정답 시 크리티컬 · 스테이지 클리어 시 HP 회복</p>
      {loading&&<p role="status">서버에서 진행 중인 게임을 확인하고 있습니다…</p>}
      {!loading&&config&&!config.available&&<p role="status">게임이 아직 열려 있지 않습니다. 개발 DB와 게임 공개 설정을 확인해 주세요.</p>}
      {errorPanel}
      <button className="itb-main-button" type="button" disabled={blocked||!config?.available} onClick={start}>{busy?'경기 생성 중…':'배틀 시작 →'}</button>
      {!loading&&!error&&!config?.available&&<button type="button" className="itb-secondary" onClick={refresh}>다시 확인</button>}
      <small className="itb-note">{rewardHelp(config)}</small>
      <RankingsPanel initialMode={mode} enabled={!blocked&&config?.rankings_available}/>
      <Records {...game} disabled={blocked||!config}/>
    </div>
  </section>

  if(battle.phase==='finished'&&!finalFeedback){
    const seconds=Math.max(0,Math.round((Date.parse(battle.finished_at)-Date.parse(battle.created_at))/1000)||0)
    const won=battle.result==='VICTORY'
    const reward=rewardMessage(battle.xp)
    const description={VICTORY:'모든 바이러스를 물리쳤습니다!',DEFEAT:'다시 도전해 최고 기록을 갱신하세요.',EXHAUSTED:'출제 가능한 문제가 모두 소진되었습니다.',EXPIRED:'게임의 최대 유지 시간이 지났습니다.',ABANDONED:'게임을 종료했습니다.'}
    return <section className="itb-shell"><div className="itb-setup itb-result">
      <div className="itb-kicker">BATTLE RESULT</div>
      <h1 className={won?'itb-win':''}>{RESULT_LABELS[battle.result]||'게임 종료'}</h1>
      <p>{description[battle.result]}</p>
      <div className="itb-final-score"><small>FINAL SCORE</small><strong>{fmt(battle.score)}</strong></div>
      <div className="itb-result-grid"><div>클리어 <b>{battle.cleared} / 5</b></div><div>정답 <b>{battle.correct}</b></div><div>오답 <b>{battle.wrong}</b></div><div>최고 콤보 <b>{battle.best_combo}</b></div><div>플레이 시간 <b>{Math.floor(seconds/60)}분 {seconds%60}초</b></div><div>남은 HP <b>{battle.hp}</b></div></div>
      {errorPanel}
      <button className="itb-main-button" type="button" disabled={blocked||!config?.available} onClick={start}>{busy?'경기 생성 중…':'다시 도전'}</button>
      <button className="itb-secondary" type="button" disabled={blocked} onClick={reset}>난이도 변경</button>
      <small className="itb-note">서버에 저장된 결과 · {battle.ranked?'공식 랭킹 반영':battle.rank_scope==='practice'&&['VICTORY','DEFEAT'].includes(battle.status)?'개발용 기록':'랭킹 제외'}</small>
      <div className={'itb-xp-result '+(reward.awarded?'itb-xp-awarded':'')} aria-live="polite"><small>XP REWARD</small><strong>{reward.title}</strong><p>{reward.description}</p></div>
      <RankingsPanel key={battle.run_id} initialMode={battle.mode} enabled={!blocked&&config?.rankings_available}/>
      <Records {...game} disabled={blocked}/>
    </div></section>
  }

  const stage=battle.stage_info
  const f=battle.feedback
  const q=battle.question
  const stageCount=config?.stages?.length||5
  if(!q||!stage)return <section className="itb-shell"><div className="itb-setup">
    <p role="alert">서버의 경기 정보가 불완전합니다. 경기 상태를 다시 확인해 주세요.</p>
    {errorPanel}
    <button type="button" className="itb-secondary" disabled={loading||busy} onClick={refresh}>경기 상태 다시 확인</button>
  </div></section>

  return <section className="itb-shell">
    <header className="itb-header"><div><div className="itb-kicker">IT BATTLE · {MODES[battle.mode]?.label}</div><h2>{battle.stage===stageCount-1?'FINAL BOSS':'STAGE '+String(battle.stage+1).padStart(2,'0')}</h2></div><div className="itb-score"><small>SCORE</small><strong>{fmt(battle.score)}</strong></div></header>
    <div className="itb-steps" aria-label="스테이지 진행">{Array.from({length:stageCount},(_,i)=><div key={i} className={i<battle.cleared?'itb-done':i===battle.stage?'itb-current':''}>{i+1}</div>)}</div>
    <div className="itb-arena">
      <div className="itb-combatant"><Meter name="PLAYER" value={battle.hp} max={MAX_HP}/><Fighter key={'hero-'+q.id+'-'+Boolean(f)} effect={f?(f.correct?'itb-strike':'itb-hit'):''} defeated={battle.hp===0}/></div>
      <div className="itb-versus">VS</div>
      <div className="itb-combatant"><Meter name={stage.name} value={battle.enemy_hp} max={stage.hp} enemy/><Fighter key={'foe-'+q.id+'-'+Boolean(f)} enemy stage={battle.stage} effect={f?(f.correct?'itb-hit':'itb-strike'):''} defeated={battle.enemy_hp===0}/></div>
      {f&&<div key={q.id} className={'itb-damage '+(f.correct?'itb-damage-enemy':'itb-damage-player')}>{f.critical?'CRITICAL! ':''}−{f.correct?f.attack:f.damage}</div>}
    </div>
    <div className="itb-combo" aria-live="polite"><span>연속 정답 <b>{battle.combo}</b></span>{battle.combo>=3&&<strong>⚡ CRITICAL COMBO</strong>}<span>최고 {battle.best_combo}</span></div>
    <div className="itb-question">
      <div className="itb-question-meta"><span>Q{battle.question_no} · {q.category} · {LEVEL_LABEL[q.difficulty]}</span><strong className={live&&ms<5000?'itb-time-danger':''}>{live?(busy?'확인 중…':'00:'+String(Math.ceil(ms/1000)).padStart(2,'0')):'채점 완료'}</strong></div>
      <div className="itb-timer" role="progressbar" aria-label="남은 시간" aria-valuenow={Math.ceil(ms/1000)} aria-valuemin={0} aria-valuemax={15}><div style={{width:ms/QUESTION_MS*100+'%'}}/></div>
      <h3>{q.prompt}</h3>
      <div className="itb-options">{q.options.map(option=><button key={option.id} type="button" disabled={blocked||!live||ms<=0} onClick={()=>answer(option.id)} className={'itb-option '+(f&&option.id===f.correct_id?'itb-correct':f&&option.id===f.selected?'itb-wrong':'')}><span>{option.id}</span>{option.text}</button>)}</div>
      {f&&<div className={'itb-feedback '+(f.correct?'itb-good':'itb-bad')} aria-live="polite"><strong>{f.correct?(f.critical?'크리티컬 공격 성공!':'정답! 공격 성공'):f.expired?'시간 초과!':'오답! 피격'}</strong><p>{f.explanation}</p>{f.combo_heal&&<p>5 콤보 보상: HP 최대 10 회복</p>}{f.cleared&&<p>스테이지 클리어! +{fmt(f.bonus)}점{!battle.result?' · 다음 스테이지에서 HP 최대 15 회복':''}</p>}<button type="button" className="itb-main-button" disabled={blocked} onClick={finalFeedback?()=>setShowFinal(true):next}>{finalFeedback?'결과 보기':busy?'문제 불러오는 중…':f.cleared?'다음 스테이지 →':'다음 문제 →'}</button></div>}
      {busy&&!f&&<p className="itb-note" role="status">서버에서 채점하고 있습니다…</p>}
      {errorPanel}
    </div>
    <footer className="itb-footer"><small>서버 연동 · {battle.ranked?'공식 랭킹 경기':'연습 경기'}</small>{battle.status==='RUNNING'&&<button type="button" className="itb-secondary" disabled={blocked} onClick={()=>{if(window.confirm('현재 게임을 종료하고 기록을 저장할까요?'))abandon()}}>게임 종료</button>}</footer>
  </section>
}
