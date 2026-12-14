// API contract from #232 (ada8be6). No user ID or response cache is kept here.
const CATEGORIES = new Set(['all', 'comment', 'like'])

export function createNotificationApi(request) {
  if (typeof request !== 'function') throw new TypeError('request must be a function')

  return {
    async getNotifications({ category = 'all', limit = 20, cursor = null, signal } = {}) {
      if (!CATEGORIES.has(category)) throw new RangeError('올바른 알림 카테고리가 아닙니다.')
      if (!Number.isInteger(limit) || limit < 1 || limit > 50) throw new RangeError('조회 범위는 1~50건입니다.')
      if (cursor !== null && (typeof cursor !== 'string' || cursor.length < 1 || cursor.length > 160)) {
        throw new RangeError('올바른 알림 커서가 아닙니다.')
      }
      const query = new URLSearchParams({ category, limit: String(limit) })
      if (cursor !== null) query.set('cursor', cursor)
      return request(`/notifications?${query}`, { credentials: 'include', cache: 'no-store', signal })
    },
    async getUnreadCounts({ signal } = {}) {
      return request('/notifications/unread-count', { credentials: 'include', cache: 'no-store', signal })
    },
    async markNotificationRead(notificationId, { signal } = {}) {
      if (!Number.isSafeInteger(notificationId) || notificationId < 1) throw new RangeError('올바른 알림 ID가 아닙니다.')
      return request(`/notifications/${notificationId}/read`, { method: 'PATCH', credentials: 'include', cache: 'no-store', signal })
    },
    async markAllNotificationsRead({ signal } = {}) {
      return request('/notifications/read-all', { method: 'PATCH', credentials: 'include', cache: 'no-store', signal })
    },
  }
}
