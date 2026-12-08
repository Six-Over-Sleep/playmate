import assert from 'node:assert/strict'
import test from 'node:test'
import { ALL_PERIODS, buildHallPeriodOptions } from './hallPeriods.js'

const values = (options) => options.map((option) => option.value)

test('첫 선택지는 전체 기간이다', () => {
  const [first] = buildHallPeriodOptions(new Date(2026, 11, 8), '2026-H2')
  assert.deepEqual(first, { value: ALL_PERIODS, label: '전체 기간' })
})

test('시작 반기와 같은 시기에는 시작 반기만 있고 아직 오지 않은 반기는 없다', () => {
  const options = buildHallPeriodOptions(new Date(2026, 11, 8), '2026-H2')
  assert.deepEqual(values(options), [ALL_PERIODS, '2026-H2'])
  assert.equal(options[1].label, '2026년 하반기')
})

test('연말까지는 하반기만, 새해 1월 1일부터 그 해 상반기가 생긴다', () => {
  assert.deepEqual(values(buildHallPeriodOptions(new Date(2026, 11, 31), '2026-H2')), [ALL_PERIODS, '2026-H2'])
  assert.deepEqual(values(buildHallPeriodOptions(new Date(2027, 0, 1), '2026-H2')), [ALL_PERIODS, '2027-H1', '2026-H2'])
})

test('상반기(1~6월) 동안에는 그 해 하반기를 만들지 않는다', () => {
  const june = buildHallPeriodOptions(new Date(2027, 5, 30), '2026-H2')
  assert.deepEqual(values(june), [ALL_PERIODS, '2027-H1', '2026-H2'])
})

test('7월이 되면 하반기가 추가되고 최신 반기가 위에 온다', () => {
  const options = buildHallPeriodOptions(new Date(2027, 6, 1), '2026-H2')
  assert.deepEqual(values(options), [ALL_PERIODS, '2027-H2', '2027-H1', '2026-H2'])
  assert.equal(options[1].label, '2027년 하반기')
  assert.equal(options[2].label, '2027년 상반기')
})

test('시작 반기 이전은 만들지 않는다', () => {
  const options = buildHallPeriodOptions(new Date(2028, 0, 1), '2026-H2')
  assert.ok(!values(options).includes('2026-H1'))
})

test('시작 반기보다 이른 날짜에는 전체 기간만 남는다', () => {
  assert.deepEqual(values(buildHallPeriodOptions(new Date(2026, 2, 1), '2026-H2')), [ALL_PERIODS])
})
