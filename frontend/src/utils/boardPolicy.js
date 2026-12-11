import policy from '../../../shared/boardPolicy.json'
export const BOARD_PAGE_SIZE = policy.pageSize
export const NOTICE_BOARD_NAME = policy.noticeBoardName
export const FREE_BOARD_NAME = policy.freeBoardName
export const postImageLimits = policy.images

// 공감 기준으로 자동 선정되는 특별 게시판 id (서버 /boards/featured/{kind} 의 kind와 같다)
export const HALL_BOARD_ID = 'hall-of-fame'
export const HOT_BOARD_ID = 'hot'
export { ALL_PERIODS } from './hallPeriods'

/** 30일은 "한 달", 그 외는 "N일"로 읽기 쉽게 표현한다. */
function daysLabel(days) {
  return days === 30 ? '한 달' : `${days}일`
}

/** 선정 기준 안내 문구. 숫자는 서버와 공유하는 boardPolicy.json에서 가져온다. */
export const hallDescription = `공감 ${policy.hallMinLikes}개를 받으면 명예의 전당에 자동 선정됩니다.`
export const hotDescription = `최근 ${daysLabel(policy.hotDays)}간 공감 ${policy.hotMinLikes}개를 받으면 HOT 게시물로 자동 선정됩니다.`

export default policy
