import { apiRequest } from './apiClient'
import { buildReportPayload } from '../utils/reports'

/** 게시글·댓글·쪽지 공통 신고 API(#213). 대상은 콘텐츠 ID로만 지정한다. */
export const reportApi = {
  /** targetType: 'POST' | 'COMMENT' | 'MESSAGE'. 응답: { status: 'RECEIVED', hidden } */
  create({ targetType, targetId, reasonCode, detail }) {
    return apiRequest('/reports', {
      method: 'POST',
      body: JSON.stringify(buildReportPayload({ targetType, targetId, reasonCode, detail })),
    })
  },
}
