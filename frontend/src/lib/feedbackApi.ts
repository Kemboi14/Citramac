import { apiRequest } from "./apiClient";

export interface FeedbackEntry {
  id: string;
  created_at: string;
  name: string;
  role_designation: string;
  years_of_practice: number;
  rating: number | null;
  works_well: string;
  needs_improvement: string;
  follow_up: string;
  organization_name: string;
  branch_name: string;
}

export interface FeedbackListItem {
  id: string;
  created_at: string;
  name: string;
  rating: number | null;
  organization_name: string;
  branch_name: string;
}

export interface MyFeedback {
  name: string;
  suggested_role: string;
}

export interface FeedbackPayload {
  role_designation: string;
  years_of_practice: number | null;
  rating: number | null;
  works_well: string;
  needs_improvement: string;
  follow_up: string;
}

export interface PlatformFeedbackPage {
  count: number;
  page: number;
  page_size: number;
  results: FeedbackListItem[];
  organizations: { id: string; name: string; branches: { id: string; name: string }[] }[];
}

export function getMyFeedback(accessToken: string) {
  return apiRequest<MyFeedback>("/platform/feedback/", { accessToken });
}

export function giveFeedback(accessToken: string, payload: FeedbackPayload) {
  return apiRequest<FeedbackEntry>("/platform/feedback/", {
    method: "POST",
    body: payload,
    accessToken,
  });
}

export function listPlatformFeedback(
  accessToken: string,
  filters: { organization?: string; branch?: string; q?: string; page?: number },
) {
  const params = new URLSearchParams();
  if (filters.organization) params.set("organization", filters.organization);
  if (filters.branch) params.set("branch", filters.branch);
  if (filters.q) params.set("q", filters.q);
  if (filters.page && filters.page > 1) params.set("page", String(filters.page));
  const query = params.toString();
  return apiRequest<PlatformFeedbackPage>(`/platform/feedback/all/${query ? `?${query}` : ""}`, {
    accessToken,
  });
}

export function getPlatformFeedback(accessToken: string, id: string) {
  return apiRequest<FeedbackEntry>(`/platform/feedback/all/${encodeURIComponent(id)}/`, {
    accessToken,
  });
}

/** When feedback was sent, e.g. "2 Dec 2026, 08:48". */
export function sentOn(iso: string) {
  return new Date(iso).toLocaleString(undefined, {
    day: "numeric",
    month: "short",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}
