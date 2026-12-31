import test from 'node:test'
import assert from 'node:assert/strict'
import {readFileSync} from 'node:fs'
import {rewardMessage,rewardHelp} from './xpPresentation.mjs'

test('awarded label uses server amount and level',()=>{
  const result=rewardMessage({status:'AWARDED',amount:20,level:2})
  assert.equal(result.title,'+20 XP')
  assert.equal(result.awarded,true)
  assert.match(result.description,/레벨 2/)
})
test('repeat daily or cap never claims award',()=>{
  for(const status of ['ALREADY','DAILY_LIMIT']) assert.equal(rewardMessage({status,amount:0}).awarded,false)
  assert.match(rewardMessage({status:'ALREADY'}).description,/하루 한 번/)
})
test('practice and development display no XP',()=>{
  assert.match(rewardMessage({status:'INELIGIBLE',reason:'PRACTICE'}).description,/연습/)
  assert.match(rewardMessage({status:'INELIGIBLE',reason:'NOT_OFFICIAL_XP_RUN'}).description,/개발/)
  assert.match(rewardHelp({xp_policy:{daily_limit:60},xp_enabled:false}),/지급되지/)
})
test('missing or unavailable reward is not fabricated',()=>{
  assert.equal(rewardMessage(null).awarded,false)
  assert.match(rewardMessage({status:'UNAVAILABLE'}).description,/지급되지/)
  assert.match(rewardHelp({xp_policy:null}),/확인할 수 없/)
})
test('daily maximum displayed from backend policy',()=>{
  assert.match(rewardHelp({xp_policy:{daily_limit:60},xp_enabled:true}),/60 XP/)
  assert.match(rewardHelp({xp_policy:{daily_limit:50},xp_enabled:true}),/50 XP/)
})
test('UI uses server XP outcome and policy rather than local award calculation',()=>{
  const src=readFileSync(new URL('./index.jsx',import.meta.url),'utf8')
  assert.match(src,/rewardMessage\(battle\.xp\)/)
  assert.match(src,/config\.xp_policy\.awards\[key\]/)
  assert.match(src,/r\.xp_awarded/)
})
