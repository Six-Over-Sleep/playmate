import { useCallback, useEffect, useRef, useState } from 'react'
import { apiRequest } from '../../../services/apiClient'
import { createBattleApi, clockAt, remainingAt, executeCommand, startCommand, submitCommand, nextCommand, isScoredFinal, unresolvedAfterRead } from './battleClient.mjs'

const api=createBattleApi(apiRequest)
const monotonic=()=>performance.now()
const errorText=e=>e?.status===401?'로그인 세션이 필요합니다. 다시 로그인한 후 시도해 주세요.':e?.message||'서버 요청에 실패했습니다.'

export function useITBattle() {
  const [mode,setMode]=useState('medium')
  const [config,setConfig]=useState(null)
  const [battle,setBattle]=useState(null)
  const [loading,setLoading]=useState(true)
  const [busy,setBusy]=useState(false)
  const [error,setError]=useState('')
  const [retryable,setRetryable]=useState(false)
  const [ms,setMs]=useState(0)
  const [showFinal,setShowFinal]=useState(false)
  const [records,setRecords]=useState(null)
  const [recordsLoading,setRecordsLoading]=useState(false)
  const [recordsError,setRecordsError]=useState('')
  const life=useRef(null)
  const locked=useRef(false)
  const pending=useRef(null)
  const uncertain=useRef(false)
  const runRef=useRef(null)
  const clock=useRef(null)
  const recordsToken=useRef(0)

  const accept=useCallback((run,showResult=false)=>{
    if(run && (!run.run_id || !['question','feedback','finished'].includes(run.phase))) throw new Error('게임 상태 응답이 올바르지 않습니다.')
    runRef.current=run
    clock.current=run?clockAt(run,monotonic()):null
    setMs(remainingAt(clock.current,monotonic()))
    setBattle(run)
    if(run) setMode(run.mode)
    setShowFinal(showResult||!isScoredFinal(run))
  },[])

  const load=useCallback(async(token,signal,knownId=null)=>{
    setLoading(true)
    setError('')
    try {
      const [cfg,response]=await Promise.all([api.config(signal),knownId?api.get(knownId,signal).then(run=>({run})):api.current(signal)])
      if(life.current!==token)return
      setConfig(cfg)
      accept(response.run,true)
    } catch(e) {
      if(life.current===token&&!signal?.aborted)setError(errorText(e))
    } finally {
      if(life.current===token) {setLoading(false);locked.current=false}
    }
  },[accept])

  useEffect(()=>{
    const token={}
    life.current=token
    locked.current=true
    const controller=new AbortController()
    void load(token,controller.signal)
    return ()=>{life.current=null;controller.abort();recordsToken.current++}
  },[load])

  const perform=useCallback(async(cmd)=>{
    if(locked.current||!life.current)return
    locked.current=true
    pending.current=cmd
    uncertain.current=false
    setBusy(true);setError('');setRetryable(false)
    const token=life.current
    try {
      const run=await executeCommand(api,cmd)
      if(life.current!==token)return
      if(!run)throw new Error('경기 응답이 비어 있습니다.')
      accept(run,cmd.kind==='abandon')
      pending.current=null
      uncertain.current=false
      recordsToken.current++
      setRecords(null);setRecordsError('');setRecordsLoading(false)
    } catch(e) {
      if(life.current!==token)return
      setError(errorText(e))
      // A missing HTTP status (including lost responses) is ambiguous.
      // HTTP >=500 can also be a committed request whose reply failed.
      // Keep the original command on all failures; explicit refresh can reconcile.
      uncertain.current=(!e?.status||e.status>=500)
      setRetryable(true)
    } finally {
      if(life.current===token){locked.current=false;setBusy(false)}
    }
  },[accept])

  const start=()=>{if(!locked.current&&!pending.current&&config?.available)void perform(startCommand(mode))}
  const answer=selected=>{
    const run=runRef.current
    if(locked.current||pending.current||run?.phase!=='question')return
    // An already elapsed client timer never submits a late selected option.
    void perform(submitCommand(run,remainingAt(clock.current,monotonic())<=0?null:selected))
  }
  const next=()=>{
    const run=runRef.current
    if(locked.current||pending.current||run?.phase!=='feedback')return
    void perform(nextCommand(run))
  }
  const abandon=()=>{
    const run=runRef.current
    if(locked.current||pending.current||run?.status!=='RUNNING')return
    void perform(Object.freeze({kind:'abandon',runId:run.run_id}))
  }

  useEffect(()=>{
    if(battle?.phase!=='question')return undefined
    const tick=()=>{
      const left=remainingAt(clock.current,monotonic())
      setMs(left)
      if(left<=0&&!locked.current&&!pending.current&&runRef.current===battle){
        void perform(submitCommand(battle,null))
      }
    }
    const interval=setInterval(tick,100)
    tick()
    return ()=>clearInterval(interval)
  },[battle,perform])

  async function refresh() {
    if(locked.current||!life.current)return
    // Refresh reconciles state. If a write failed ambiguously, use Retry first.
    // Only discard a pending command after a successful read.
    locked.current=true
    const token=life.current
    setLoading(true);setError('')
    try{
      const previous=runRef.current
      const pendingStart=pending.current?.kind==='start'
      const [cfg,response]=await Promise.all([api.config(),previous&&!pendingStart?api.get(previous.run_id).then(run=>({run})):api.current()])
      if(life.current!==token)return
      setConfig(cfg)
      accept(response.run||(pendingStart&&previous?.phase==='finished'?previous:null),true)
      if(uncertain.current&&unresolvedAfterRead(pending.current,response.run)) {
        setRetryable(true)
        setError('서버 상태가 아직 바뀌지 않았습니다. 기존 요청을 같은 ID로 다시 시도해 주세요.')
      } else {pending.current=null;uncertain.current=false;setRetryable(false)}
    }catch(e){
      if(life.current===token)setError(errorText(e))
    }finally{
      if(life.current===token){locked.current=false;setLoading(false)}
    }
  }
  const retry=()=>{if(pending.current)void perform(pending.current)}
  const reset=()=>{if(!locked.current&&!pending.current&&runRef.current?.phase==='finished'){accept(null,true);setError('')}}
  async function loadRecords(){
    if(!life.current||recordsLoading)return
    const token=life.current
    const sequence=++recordsToken.current
    setRecordsLoading(true);setRecordsError('')
    try{
      const data=await api.records()
      if(life.current===token&&recordsToken.current===sequence)setRecords(data.records)
    }catch(e){
      if(life.current===token&&recordsToken.current===sequence)setRecordsError(errorText(e))
    }finally{
      if(life.current===token&&recordsToken.current===sequence)setRecordsLoading(false)
    }
  }

  return {mode,setMode,config,battle,loading,busy,error,retryable,ms,showFinal,setShowFinal,
    start,answer,next,abandon,refresh,retry,reset,records,recordsLoading,recordsError,loadRecords}
}
