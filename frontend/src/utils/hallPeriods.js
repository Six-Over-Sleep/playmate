/** 명예의 전당 기간(반기) 선택지. 오늘 날짜까지 존재하는 반기만 만들고 아직 오지 않은 반기는 만들지 않는다. */

// 명예의 전당 기간 선택에서 "전체 기간"을 뜻하는 값
export const ALL_PERIODS = ''

const HALF_LABEL = { 1: '상반기', 2: '하반기' }

/** period 값은 서버 계약과 같은 "YYYY-H1" / "YYYY-H2" 형식이다. */
export function periodValue(year, half) {
  return `${year}-H${half}`
}

export function periodLabel(year, half) {
  return `${year}년 ${HALF_LABEL[half]}`
}

/** "2026-H2" → { year: 2026, half: 2 } */
function parsePeriod(value) {
  const [year, half] = value.split('-H')
  return { year: Number(year), half: Number(half) }
}

/** 최신 반기가 위에 오도록 [{value, label}]을 만든다. 맨 앞은 전체 기간. 시작 반기(startPeriod, 예: "2026-H2")는 공유 정책값을 넘겨받는다. */
export function buildHallPeriodOptions(now, startPeriod) {
  const start = parsePeriod(startPeriod)
  const currentYear = now.getFullYear()
  const currentHalf = now.getMonth() < 6 ? 1 : 2
  const options = []
  for (let year = currentYear; year >= start.year; year -= 1) {
    for (const half of [2, 1]) {
      const afterNow = year === currentYear && half > currentHalf
      const beforeStart = year === start.year && half < start.half
      if (afterNow || beforeStart) continue
      options.push({ value: periodValue(year, half), label: periodLabel(year, half) })
    }
  }
  return [{ value: ALL_PERIODS, label: '전체 기간' }, ...options]
}
