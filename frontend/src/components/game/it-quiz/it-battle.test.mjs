import test from 'node:test'
import assert from 'node:assert/strict'
import {readFileSync} from 'node:fs'
import {createBattleApi,newRequestId,startCommand,submitCommand,nextCommand,executeCommand,clockAt,remainingAt,isScoredFinal,unresolvedAfterRead} from './battleClient.mjs'

const RUN_ID='9007199254740993'
const Q_ID='9007199254740995'
const UUID='00000000-0000-4000-8000-000000000001'
const RUN={run_id:RUN_ID,status:'RUNNING',phase:'question',remaining_ms:12345,question:{id:Q_ID,options:[{id:'A',text:'a'},{id:'B',text:'b'}]}}
const FEEDBACK={...RUN,phase:'feedback',feedback:{correct:true,correct_id:'A',explanation:'server explanation'}}
const FINISHED={...FEEDBACK,status:'VICTORY',phase:'finished',result:'VICTORY'}
function setup(reply={run:RUN}){
  const calls=[]
  const api=createBattleApi(async(path,options)=>{calls.push({path,options});return reply})
  return {api,calls}
}
const body=call=>JSON.parse(call.options.body)

test('config, current, run, records use common API paths and no-store',async()=>{
  const {api,calls}=setup()
  await api.config();await api.current();await api.get(RUN_ID);await api.records()
  assert.deepEqual(calls.map(c=>c.path),['/gamezone/it-quiz/config','/gamezone/it-quiz/runs/current','/gamezone/it-quiz/runs/'+RUN_ID,'/gamezone/it-quiz/me/records?limit=20'])
  assert.ok(calls.every(c=>c.options.cache==='no-store'))
})
test('start posts only difficulty and UUID, unwraps the server run',async()=>{
  const {api,calls}=setup()
  const cmd=startCommand('medium',UUID)
  assert.equal(await executeCommand(api,cmd),RUN)
  assert.equal(calls[0].options.method,'POST')
  assert.deepEqual(body(calls[0]),{difficulty:'medium',request_id:UUID})
})
test('submission sends string bigint IDs and shuffled option ID, never local score',async()=>{
  const {api,calls}=setup({run:FEEDBACK,duplicate:false})
  const res=await executeCommand(api,submitCommand(RUN,'B',UUID))
  assert.equal(res,FEEDBACK)
  assert.equal(calls[0].path,'/gamezone/it-quiz/runs/'+RUN_ID+'/submissions')
  assert.deepEqual(body(calls[0]),{question_id:Q_ID,selected:'B',request_id:UUID})
})
test('timeout submits null to server',async()=>{
  const {api,calls}=setup()
  await executeCommand(api,submitCommand(RUN,null,UUID))
  assert.equal(body(calls[0]).selected,null)
})
test('retries reuse identical immutable submission and start UUID',async()=>{
  const {api,calls}=setup()
  const submit=submitCommand(RUN,'A',UUID)
  const start=startCommand('hard',UUID)
  assert.ok(Object.isFrozen(submit))
  await executeCommand(api,submit);await executeCommand(api,submit)
  await executeCommand(api,start);await executeCommand(api,start)
  assert.equal(calls[0].options.body,calls[1].options.body)
  assert.equal(calls[2].options.body,calls[3].options.body)
})
test('next uses current question ID and returns plain run',async()=>{
  const {api,calls}=setup(RUN)
  assert.equal(await executeCommand(api,nextCommand(FEEDBACK)),RUN)
  assert.equal(calls[0].path,'/gamezone/it-quiz/runs/'+RUN_ID+'/next')
  assert.deepEqual(body(calls[0]),{question_id:Q_ID})
})
test('abandon calls endpoint rather than dropping local state',async()=>{
  const {api,calls}=setup(FINISHED)
  await executeCommand(api,{kind:'abandon',runId:RUN_ID})
  assert.equal(calls[0].path,'/gamezone/it-quiz/runs/'+RUN_ID+'/abandon')
  assert.equal(calls[0].options.method,'POST')
  assert.equal(calls[0].options.body,undefined)
})
test('remaining time uses monotonic elapsed time, not local calendar',()=>{
  const clock=clockAt(RUN,1000)
  assert.equal(remainingAt(clock,3000),10345)
  assert.equal(remainingAt(clock,100000),0)
  assert.equal(remainingAt(clockAt(FEEDBACK,1),2),0)
  assert.equal(remainingAt(clockAt({...RUN,remaining_ms:20000},0),0),15000)
})
test('rejects invalid phase, choices and IDs before sending',async()=>{
  assert.throws(()=>submitCommand(FEEDBACK,'A',UUID))
  assert.throws(()=>submitCommand(RUN,'E',UUID))
  const {api}=setup()
  assert.throws(()=>api.get('../not-id'))
})
test('final answered question feedback is visible until result screen',()=>{
  assert.equal(isScoredFinal(FINISHED),true)
  assert.equal(isScoredFinal({...FINISHED,result:'EXPIRED'}),false)
  assert.equal(isScoredFinal(null),false)
})
test('uncertain submit read preserves request until phase or question changes',()=>{
  const cmd=submitCommand(RUN,'A',UUID)
  assert.equal(unresolvedAfterRead(cmd,RUN),true)
  assert.equal(unresolvedAfterRead(cmd,FEEDBACK),false)
  assert.equal(unresolvedAfterRead(cmd,{...RUN,question:{id:'99'}}),false)
  assert.equal(unresolvedAfterRead(cmd,FINISHED),false)
})
test('uncertain start, next and abandon reconcile with authoritative state',()=>{
  assert.equal(unresolvedAfterRead(startCommand('easy',UUID),null),true)
  assert.equal(unresolvedAfterRead(startCommand('easy',UUID),RUN),false)
  assert.equal(unresolvedAfterRead(nextCommand(FEEDBACK),FEEDBACK),true)
  assert.equal(unresolvedAfterRead(nextCommand(FEEDBACK),RUN),false)
  assert.equal(unresolvedAfterRead({kind:'abandon',runId:RUN_ID},RUN),true)
  assert.equal(unresolvedAfterRead({kind:'abandon',runId:RUN_ID},FINISHED),false)
})
test('propagates HTTP errors without fabricating fallback data',async()=>{
  const api=createBattleApi(async()=>{throw Object.assign(new Error('login required'),{status:401})})
  await assert.rejects(api.current(),e=>e.status===401)
})
test('network deadline aborts and rejects with retry message',async()=>{
  const api=createBattleApi((_,options)=>new Promise((resolve,reject)=>options.signal.addEventListener('abort',()=>reject(new Error('aborted')),{once:true})),{timeoutMs:10})
  await assert.rejects(api.current(),/응답 시간이 초과/)
})
test('UUID generation works on local secure contexts and fallback',()=>{
  assert.match(newRequestId(),/^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/)
  assert.match(newRequestId({getRandomValues:b=>b.fill(7)}),/^07070707-0707-4707-8707-070707070707$/)
})
test('runtime files do not import the legacy question bank or local scoring engine',()=>{
  for(const f of ['index.jsx','useITBattle.js','battleClient.mjs']){
    const src=readFileSync(new URL(f,import.meta.url),'utf8')
    assert.doesNotMatch(src,/practiceQuestions\.json|battleEngine\.mjs|correctIndex|startBattle\(|submitAnswer\(/)
  }
})
