import test from 'node:test'
import assert from 'node:assert/strict'
import {readFileSync} from 'node:fs'
import {createBattleApi} from './battleClient.mjs'

test('rankings uses existing authenticated API transport and mode-specific URL',async()=>{
  const calls=[]
  const payload={available:true,scope:'practice',difficulty:'hard',items:[],me:null,stats:{played:0},xp_enabled:false}
  const api=createBattleApi(async(path,opts)=>{calls.push({path,opts});return payload})
  assert.equal(await api.rankings('hard',20),payload)
  assert.equal(calls[0].path,'/gamezone/it-quiz/rankings?difficulty=hard&limit=20')
  assert.equal(calls[0].opts.cache,'no-store')
  assert.equal(calls[0].opts.method,undefined)
})
test('rankings accepts all three supported difficulties and bounded limits',async()=>{
  const urls=[]
  const api=createBattleApi(async(path)=>{urls.push(path);return {}})
  for(const d of ['easy','medium','hard'])await api.rankings(d,100)
  assert.equal(urls.length,3)
  for(const url of urls)assert.match(url,/limit=100$/)
})
test('rejects corrupted difficulty or invalid limit without making request',()=>{
  const api=createBattleApi(()=>{throw new Error('should not be called')})
  for(const difficulty of ['all','EASY','medium&limit=1000','__proto__'])assert.throws(()=>api.rankings(difficulty),/조회 조건/)
  for(const limit of [0,101,1.5,NaN,'20'])assert.throws(()=>api.rankings('easy',limit),/조회 조건/)
})
test('propagates auth failure, no fake ranking fallback',async()=>{
  const api=createBattleApi(async()=>{throw Object.assign(new Error('auth required'),{status:401})})
  await assert.rejects(api.rankings('medium'),e=>e.status===401)
})
test('mode switch can abort pending ranking query',async()=>{
  const controller=new AbortController()
  const api=createBattleApi((_,opts)=>new Promise((resolve,reject)=>{
    opts.signal.addEventListener('abort',()=>reject(new Error('aborted')),{once:true})
  }))
  const pending=api.rankings('easy',20,controller.signal)
  controller.abort()
  await assert.rejects(pending,/aborted/)
})
test('ranking screen renders server ranks instead of recalculating locally',()=>{
  const src=readFileSync(new URL('./RankingsPanel.jsx',import.meta.url),'utf8')
  assert.match(src,/current\.me\.rank/)
  assert.match(src,/r\.rank/)
  assert.match(src,/개발용 랭킹/)
  assert.doesNotMatch(src,/\.sort\(|practiceQuestions|battleEngine/)
})
