import { test } from 'node:test'
import assert from 'node:assert/strict'
import { GAMES, findGame, rankingPath, recordsPath, rankValue, duration, rate, resultLabels, outcomeLabel, pageInfo, difficultyLabel, overallRankingPath, RANKING_PERIODS } from './gameOverviewModel.js'

test('six unique public game IDs and expected default difficulties', () => {
  assert.equal(new Set(GAMES.map(g=>g.id)).size, 6)
  assert.equal(findGame('typing').defaultDifficulty,'NORMAL')
  assert.equal(findGame('coding-battle').defaultDifficulty,'ALL')
  assert.equal(findGame('typing-race'),undefined)
})
test('overview requests one endpoint with period and scope', () => assert.equal(rankingPath('',{period:'week',scope:'cohort'}),'/gamezone/rankings/overview?period=week&scope=cohort'))
test('detail request uses correct difficulty and page', () => assert.equal(rankingPath('maze',{difficulty:'HARD',offset:20}),'/gamezone/rankings/maze?period=all&scope=all&difficulty=HARD&limit=20&offset=20'))
test('unknown game ID cannot form API path', () => { assert.throws(()=>rankingPath('../me/stats')); assert.throws(()=>recordsPath('invalid')) })
test('history request owner is session-based; game and paging only', () => { assert.equal(recordsPath('linux',20),'/gamezone/me/records?limit=20&offset=20&game=linux'); assert.equal(recordsPath(''),'/gamezone/me/records?limit=20&offset=0') })
test('metrics use real game units', () => { assert.equal(rankValue('typing',{value:120}),'120타/분'); assert.equal(rankValue('maze',{value:32000}),'32초'); assert.equal(rankValue('linux',{value:3,score:900}),'3개 · 900점'); assert.equal(rankValue('coding-battle',{value:5}),'5승'); assert.equal(rankValue('python-block',{value:1200}),'1,200점'); assert.equal(rankValue('it-quiz',{value:300}),'300점') })
test('missing data is not a zero rate, legitimate zero is displayed', () => { assert.equal(rate(null),'—'); assert.equal(rate(0),'0%'); assert.equal(duration(null),'—'); assert.equal(duration(0),'0초'); assert.equal(rankValue('maze',null),'—') })
test('labels reflect solo and versus outcomes including draws', () => { assert.equal(resultLabels('maze').rate,'성공률'); assert.equal(resultLabels('it-quiz').rate,'승률'); assert.equal(outcomeLabel('coding-battle','DRAW'),'무승부'); assert.equal(outcomeLabel('typing','WIN'),'성공') })
test('pagination handles empty, partial and full pages', () => { assert.deepEqual(pageInfo(0,0,20),{current:1,pages:1,previous:false,next:false}); assert.deepEqual(pageInfo(21,20,20),{current:2,pages:2,previous:true,next:false}); assert.equal(pageInfo(21,0,20).next,true) })
test('difficulty displays backend aliases', () => { assert.equal(difficultyLabel('INTERMEDIATE'),'중급'); assert.equal(difficultyLabel('medium'),'중급'); assert.equal(difficultyLabel(null),'—') })


test('overall ranking defaults to weekly top five', () => {
  assert.equal(
    overallRankingPath(),
    '/gamezone/rankings/overall?period=week&scope=all&limit=5&offset=0'
  )
})

test('overall rankings support all four periods', () => {
  assert.deepEqual(
    RANKING_PERIODS.map(([id]) => id),
    ['day', 'week', 'month', 'all']
  )

  for (const [period] of RANKING_PERIODS) {
    assert.equal(
      overallRankingPath({
        period,
        scope: 'cohort',
        limit: 20,
        offset: 40,
      }),
      `/gamezone/rankings/overall?period=${period}&scope=cohort&limit=20&offset=40`
    )
  }
})

test('individual game rankings support daily filtering', () => {
  assert.equal(
    rankingPath('maze', { period: 'day' }),
    '/gamezone/rankings/maze?period=day&scope=all&difficulty=NORMAL&limit=20&offset=0'
  )
})
