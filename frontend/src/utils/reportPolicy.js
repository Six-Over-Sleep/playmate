import policy from '../../../shared/reportPolicy.json'

// 백엔드(core/report_policy.py)와 같은 파일을 읽어 신고 사유·글자 수 기준이 어긋나지 않게 한다.
export const REPORT_REASONS = policy.reasons
export const REPORT_DETAIL_MAX_LENGTH = policy.detailMaxLength
/** 관리자 화면 표시용. 예전 사유(HATE)도 이름을 보여준다. */
export const REPORT_REASON_LABELS = {
  ...Object.fromEntries(policy.reasons.map((reason) => [reason.code, reason.label])),
  ...policy.legacyReasonLabels,
}
export default policy
