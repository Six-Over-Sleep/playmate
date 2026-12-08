/** 명예의 전당 기간(반기) 선택지. 오늘 날짜까지 존재하는 반기만 만들고 아직 오지 않은 반기는 만들지 않는다. */

// 명예의 전당 기록이 시작되는 반기(2026년 하반기)
const START = { year: 2026, half: 2 }

export const ALL_PERIODS = 'latest'

const HALF_LABEL = { 1: '상반기', 2: '하반기' }

/** period 값은 서버 계약과 같은 "YYYY-H1" / "YYYY-H2" 형식이다. */
export function periodValue(year, half) {
  return `${year}-H${half}`
}

export function periodLabel(year, half) {
  return `${year}년 ${HALF_LABEL[half]}`
}

/** 최신 반기가 위에 오도록 [{value, label}]을 만든다. 맨 앞은 전체 기간. */
export function buildHallPeriodOptions(now = new Date()) {
  const currentYear = now.getFullYear()
  const currentHalf = now.getMonth() < 6 ? 1 : 2
  const options = []
  for (let year = currentYear; year >= START.year; year -= 1) {
    for (const half of [2, 1]) {
      const afterNow = year === currentYear && half > currentHalf
      const beforeStart = year === START.year && half < START.half
      if (afterNow || beforeStart) continue
      options.push({ value: periodValue(year, half), label: periodLabel(year, half) })
    }
  }
  return [{ value: ALL_PERIODS, label: '전체 기간' }, ...options]
}
