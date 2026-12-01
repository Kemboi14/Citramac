import { apiRequest } from "./apiClient";
import type { Paginated } from "./organizationsApi";

export type NotificationCategory =
  | "RISK_ALERT"
  | "SYSTEM"
  | "SUBSCRIPTION"
  | "RETENTION"
  | "FACILITY_LICENCE"
  | "CARE_TASK"
  | "PRACTITIONER_PROFILE"
  | "LAB_RESULT";
export type NotificationSeverity = "INFO" | "WARNING" | "CRITICAL";

export interface Notification {
  id: string;
  category: NotificationCategory;
  severity: NotificationSeverity;
  title: string;
  body: string;
  /** The client the notice is about (name only), shown in-app; blank otherwise. */
  subject_label: string;
  /** The module it concerns, e.g. "Care plan"; blank when not about a workflow. */
  module: string;
  link: string;
  is_read: boolean;
  created_at: string;
}

export function listNotifications(
  accessToken: string,
  {
    page = 1,
    category,
    unread,
    q,
  }: { page?: number; category?: NotificationCategory; unread?: boolean; q?: string } = {},
) {
  const params = new URLSearchParams({ page: String(page) });
  if (q?.trim()) params.set("q", q.trim());
  if (category) params.set("category", category);
  if (unread) params.set("unread", "true");
  return apiRequest<Paginated<Notification>>(`/notifications/?${params}`, { accessToken });
}

export function getUnreadNotificationCount(accessToken: string) {
  return apiRequest<{ count: number }>("/notifications/unread-count/", { accessToken });
}

export function markNotificationRead(accessToken: string, id: string) {
  return apiRequest<Notification>(`/notifications/${id}/read/`, {
    method: "POST",
    accessToken,
  });
}

export function markAllNotificationsRead(accessToken: string) {
  return apiRequest<void>("/notifications/mark-all-read/", { method: "POST", accessToken });
}
