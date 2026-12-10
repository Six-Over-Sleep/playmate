import { apiRequest } from './apiClient'
import { createNotificationApi } from './notificationApiCore.js'

export const {
  getNotifications,
  getUnreadCounts,
  markNotificationRead,
  markAllNotificationsRead,
} = createNotificationApi(apiRequest)
