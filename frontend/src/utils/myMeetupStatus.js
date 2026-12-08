// 마이페이지 '내 모임' 카드의 상태 문구와 상세 이동 가능 여부를 정합니다.

// 모임장 회원 탈퇴로 모집이 종료된 모임(#211)의 안내 문구입니다.
// 모임 상세를 볼 수 없으므로 Discord 채널 이용 여부는 단정하지 않습니다.
export const HOST_WITHDRAWN_LABEL = '모임장 탈퇴로 모집 종료'

export function getMeetupStatus(state) {
  switch (String(state || '').toUpperCase()) {
    case 'OPEN': return '모집 중'
    case 'CLOSED':
    case 'CLOSE': return '모집 마감'
    default: return state || '상태 미정'
  }
}

// host_withdrawn은 마이페이지 응답 필드이며, 구버전 응답에는 없으므로 true일 때만 반영합니다.
export function getMyMeetupView(item) {
  if (item?.host_withdrawn === true) {
    return { label: HOST_WITHDRAWN_LABEL, isOpen: false, linkable: false }
  }
  const isOpen = String(item?.state || '').toUpperCase() === 'OPEN'
  return { label: getMeetupStatus(item?.state), isOpen, linkable: true }
}
