// Server-authoritative API contract. No question bank, scoring, or answer key.
export const MAX_HP = 100
export const QUESTION_MS = 15000
export const STAGE_COLORS = ['#59e0a6','#f8a65a','#92aaff','#f18cc9','#ff6e79']
export const MODES = Object.freeze({
  easy: { label:'Easy', multiplier:1 },
  medium: { label:'Normal', multiplier:1.5 },
  hard: { label:'Hard', multiplier:2 },
})
export const LEVEL_LABEL = {1:'하',3:'중',5:'상'}
const BASE='/gamezone/it-quiz'

export function newRequestId(cryptoImpl=globalThis.crypto) {
  if (cryptoImpl?.randomUUID) return cryptoImpl.randomUUID()
  const b=cryptoImpl.getRandomValues(new Uint8Array(16))
  b[6]=(b[6]&15)|64; b[8]=(b[8]&63)|128
  const s=Array.from(b,x=>x.toString(16).padStart(2,'0')).join('')
  return [s.slice(0,8),s.slice(8,12),s.slice(12,16),s.slice(16,20),s.slice(20)].join('-')
}

const id = value => {
  const s=String(value)
  if (!/^[1-9][0-9]*$/.test(s)) throw new Error('게임 또는 문제 ID가 올바르지 않습니다.')
  return s
}

export function createBattleApi(apiRequest,{timeoutMs=15000}={}) {
  async function request(path,{signal,...options}={}) {
    const controller=new AbortController()
    const abort=()=>controller.abort()
    if (signal?.aborted) abort()
    else signal?.addEventListener('abort',abort,{once:true})
    let timedOut=false
    const timer=setTimeout(()=>{timedOut=true;controller.abort()},timeoutMs)
    try {
      return await apiRequest(BASE+path,{cache:'no-store',...options,signal:controller.signal})
    } catch(e) {
      if(timedOut&&!signal?.aborted) throw new Error('응답 시간이 초과되었습니다. 같은 요청을 다시 시도해 주세요.')
      throw e
    } finally {
      clearTimeout(timer)
      signal?.removeEventListener('abort',abort)
    }
  }
  const post=(path,body)=>request(path,{method:'POST',...(body===undefined?{}:{body:JSON.stringify(body)})})
  const runPath=runId=>'/runs/'+id(runId)
  return {
    config: signal=>request('/config',{signal}),
    current: signal=>request('/runs/current',{signal}),
    get: (runId,signal)=>request(runPath(runId),{signal}),
    start: (mode,requestId)=>post('/runs',{difficulty:mode,request_id:requestId}),
    submit: (runId,questionId,selected,requestId)=>post(runPath(runId)+'/submissions',{
      question_id:id(questionId),selected,request_id:requestId,
    }),
    next: (runId,questionId)=>post(runPath(runId)+'/next',{question_id:id(questionId)}),
    abandon: runId=>post(runPath(runId)+'/abandon'),
    records: (signal)=>request('/me/records?limit=20',{signal}),
    rankings: (difficulty,limit=20,signal)=>{
      if(!Object.hasOwn(MODES,difficulty)||!Number.isInteger(limit)||limit<1||limit>100)throw new Error('랭킹 조회 조건이 올바르지 않습니다.')
      return request('/rankings?'+new URLSearchParams({difficulty,limit:String(limit)}),{signal})
    },
  }
}

// Create immutable commands once. Retries use the exact same payload & UUID.
export function startCommand(mode, requestId=newRequestId()) {
  return Object.freeze({kind:'start',mode,requestId})
}
export function submitCommand(run, selected, requestId=newRequestId()) {
  if(run.phase!=='question'||!run.question||!['A','B','C','D',null].includes(selected)) throw new Error('현재 답안을 제출할 수 없습니다.')
  return Object.freeze({kind:'submit',runId:id(run.run_id),questionId:id(run.question.id),selected,requestId})
}
export function nextCommand(run) {
  return Object.freeze({kind:'next',runId:id(run.run_id),questionId:id(run.question.id)})
}
export async function executeCommand(api,cmd) {
  switch(cmd.kind) {
    case 'start': return (await api.start(cmd.mode,cmd.requestId)).run
    case 'submit': return (await api.submit(cmd.runId,cmd.questionId,cmd.selected,cmd.requestId)).run
    case 'next': return api.next(cmd.runId,cmd.questionId)
    case 'abandon': return api.abandon(cmd.runId)
    default: throw new Error('지원하지 않는 게임 요청입니다.')
  }
}

// The server is the final authority on expiry. A monotonic elapsed-time clock
// avoids local wall-clock skew and deliberately does not shorten the server time
// by an estimated network delay (which could submit a timeout prematurely).
export function clockAt(run,receivedAt) {
  return {at:receivedAt,remaining:run.phase==='question'?Math.max(0,Math.min(QUESTION_MS,run.remaining_ms)):0}
}
export function remainingAt(clock,now) {
  return clock?Math.max(0,clock.remaining-Math.max(0,now-clock.at)):0
}
export function isScoredFinal(run) {
  return run?.phase==='finished' && ['VICTORY','DEFEAT'].includes(run.result) &&
    Boolean(run.question&&run.feedback)
}
export const RESULT_LABELS={VICTORY:'VICTORY',DEFEAT:'GAME OVER',EXHAUSTED:'문제 소진',ABANDONED:'게임 종료',EXPIRED:'시간 만료'}

// A read showing the original state does not prove an ambiguous write failed.
// Retain the original UUID until a read shows the command has taken effect.
export function unresolvedAfterRead(cmd,run) {
  if(!cmd)return false
  if(cmd.kind==='start')return !run
  if(!run||String(run.run_id)!==String(cmd.runId)||run.status!=='RUNNING')return false
  if(cmd.kind==='abandon')return true
  return String(run.question?.id)===String(cmd.questionId)&&
    ((cmd.kind==='submit'&&run.phase==='question')||(cmd.kind==='next'&&run.phase==='feedback'))
}
