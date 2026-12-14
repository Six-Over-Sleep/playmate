// 신고·차단(#213 추가 개발) 화면에서 쓰는 순수 함수. JSON·React에 의존하지 않아 node --test로 검증한다.

export const REPORT_TARGET_LABELS = { POST: '게시글', COMMENT: '댓글', MESSAGE: '쪽지' }

/**
 * 게시글·댓글의 신고 버튼 표시 조건. 실제 허용 여부는 서버가 다시 검사한다.
 * - 본인 글, 삭제된 댓글 자리표시, 운영 공지사항에는 표시하지 않는다.
 * - 탈퇴한 작성자의 글도 내용은 신고할 수 있다(쪽지는 불가).
 */
export function canReportContent(item, { isNotice = false } = {}) {
  if (!item || item.is_owner || item.is_deleted || isNotice) return false
  return true
}

/** 서버(ReportCreate)와 같은 기준: 정해진 사유 중 하나 필수, 상세는 선택(앞뒤 공백 제외 최대 글자 수). */
export function validateReport(reasonCode, detail, reasons, maxLength) {
  if (!reasons.some((reason) => reason.code === reasonCode)) return '신고 사유를 선택해주세요.'
  if (String(detail ?? '').trim().length > maxLength) {
    return `상세 사유는 최대 ${maxLength.toLocaleString()}자까지 입력할 수 있어요.`
  }
  return ''
}

/** 신고 요청 본문. 신고자·피신고자 회원 ID는 보내지 않는다(서버가 결정). */
export function buildReportPayload({ targetType, targetId, reasonCode, detail }) {
  const trimmed = String(detail ?? '').trim()
  return { target_type: targetType, target_id: targetId, reason_code: reasonCode, detail: trimmed || null }
}

/** 신고 실패 안내. 중복 신고(409)·한도(429)는 서버 문구를 그대로 쓴다. */
export function reportErrorText(error, targetType) {
  const label = REPORT_TARGET_LABELS[targetType] || '콘텐츠'
  if (error?.status === 401) return '로그인이 필요합니다. 다시 로그인해주세요.'
  if (error?.status === 409) return error.message || `이미 신고한 ${label}입니다.`
  if (error?.status === 404) return `신고할 수 있는 ${label}을(를) 찾을 수 없어요. 삭제되었거나 볼 수 없는 ${label}일 수 있어요.`
  if (error?.status === 503) return '일시적인 서버 오류입니다. 잠시 후 다시 시도해주세요.'
  return error?.message || '신고를 접수하지 못했습니다. 잠시 후 다시 시도해주세요.'
}

/** 차단·차단 해제 실패 안내. 상대방 정보가 담기지 않은 일반 문구만 쓴다. */
export function blockErrorText(error, fallback = '차단하지 못했습니다. 잠시 후 다시 시도해주세요.') {
  if (error?.status === 401) return '로그인이 필요합니다. 다시 로그인해주세요.'
  if (error?.status === 404) return '이미 처리되었거나 찾을 수 없는 항목이에요. 목록을 새로고침해주세요.'
  if (error?.status === 503) return '일시적인 서버 오류입니다. 잠시 후 다시 시도해주세요.'
  return error?.message || fallback
}
