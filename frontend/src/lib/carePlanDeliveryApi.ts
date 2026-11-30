import { apiRequest } from "./apiClient";
import type { CarePlanGoalRow, PlanAction, PlanWorkspace } from "./carePathwayApi";

// Care plan goals and who delivers each action (care_plan_delivery.py).
// Every call returns the whole plan workspace.

export interface GoalInput {
  category?: string;
  description?: string;
  expected_outcome?: string;
  target_date?: string | null;
}

export interface DeliveryInput {
  goals?: string[];
  responsible?: string;
  participants?: string[];
  frequency?: string;
  planned_sessions?: number | null;
  /** Required when changing who is responsible for a signed action. */
  reason?: string;
}

const base = (patientId: string) => `/care/clients/${patientId}/care-plan`;

export function addPlanGoal(accessToken: string, patientId: string, body: GoalInput) {
  return apiRequest<PlanWorkspace>(`${base(patientId)}/goals/`, {
    method: "POST",
    body,
    accessToken,
  });
}

export function editPlanGoal(
  accessToken: string,
  patientId: string,
  goalId: string,
  body: GoalInput,
) {
  return apiRequest<PlanWorkspace>(`${base(patientId)}/goals/${goalId}/`, {
    method: "PATCH",
    body,
    accessToken,
  });
}

export function removePlanGoal(accessToken: string, patientId: string, goalId: string) {
  return apiRequest<PlanWorkspace>(`${base(patientId)}/goals/${goalId}/`, {
    method: "DELETE",
    accessToken,
  });
}

export function endPlanGoal(
  accessToken: string,
  patientId: string,
  goalId: string,
  body: { outcome: string; reason: string },
) {
  return apiRequest<PlanWorkspace>(`${base(patientId)}/goals/${goalId}/end/`, {
    method: "POST",
    body,
    accessToken,
  });
}

export function setActionDelivery(
  accessToken: string,
  patientId: string,
  key: string,
  body: DeliveryInput,
) {
  return apiRequest<PlanWorkspace>(`${base(patientId)}/actions/${key}/delivery/`, {
    method: "PATCH",
    body,
    accessToken,
  });
}

export interface SessionInput {
  scheduled_for: string;
  duration_minutes?: number;
  mode?: "IN_PERSON" | "PHONE" | "VIDEO";
  notes?: string;
  /** Makes a retried booking return the same appointment. */
  client_request_id: string;
}

export function bookActionSession(
  accessToken: string,
  patientId: string,
  key: string,
  body: SessionInput,
) {
  return apiRequest<{ id: string; scheduled_for: string }>(
    `${base(patientId)}/actions/${key}/sessions/`,
    { method: "POST", body, accessToken },
  );
}

export function recordGoalProgress(
  accessToken: string,
  patientId: string,
  goalId: string,
  body: { status: string; note: string; source_note?: string },
) {
  return apiRequest<PlanWorkspace>(`${base(patientId)}/goals/${goalId}/progress/`, {
    method: "POST",
    body,
    accessToken,
  });
}

export function recordPlanReview(
  accessToken: string,
  patientId: string,
  body: { decision: string; summary: string; next_review_date: string | null },
) {
  return apiRequest<PlanWorkspace>(`${base(patientId)}/reviews/`, {
    method: "POST",
    body,
    accessToken,
  });
}

export function setReviewDate(accessToken: string, patientId: string, reviewDate: string) {
  return apiRequest<PlanWorkspace>(`${base(patientId)}/details/`, {
    method: "PATCH",
    body: { review_date: reviewDate },
    accessToken,
  });
}

export function setPlanOverview(
  accessToken: string,
  patientId: string,
  body: { primary_clinician?: string; formulation?: string },
) {
  return apiRequest<PlanWorkspace>(`${base(patientId)}/details/`, {
    method: "PATCH",
    body,
    accessToken,
  });
}

export interface InterventionView {
  client: {
    id: string;
    name: string;
    citramac_number: string;
    date_of_birth: string | null;
    gender: string;
  };
  plan: {
    version: number;
    signed_at: string | null;
    signed_by: string;
    primary_clinician: string;
    coordinator: string;
    review_date: string | null;
    formulation: PlanWorkspace["formulation"];
  };
  action: PlanAction & {
    title: string;
    status_display: string;
    you_are_responsible: boolean;
    /** You may close this action (responsible, primary clinician or coordinator). */
    can_complete: boolean;
    /** Goals this action is the last open work for: completing asks their outcome. */
    closing_goals: { id: string; description: string }[];
    tasks: { label: string; assignee: string; done_at: string | null }[];
  };
  modules: { code: string; name: string }[];
  goals: CarePlanGoalRow[];
  deliveries: {
    id: string;
    at: string;
    by: string;
    what: string;
    note: string;
    response: string;
    outcome: string;
    next_action: string;
    completes: boolean;
  }[];
  sessions: { id: string; at: string; with: string; status: string; upcoming: boolean }[];
  recent_notes: { id: string; type: string; at: string; author: string; you_wrote: boolean }[];
}

export function getInterventionView(accessToken: string, patientId: string, key: string) {
  return apiRequest<InterventionView>(`${base(patientId)}/actions/${key}/`, { accessToken });
}

export function completePlanAction(
  accessToken: string,
  patientId: string,
  key: string,
  summary: string,
  goalOutcomes: Record<string, string> = {},
) {
  return apiRequest<PlanWorkspace>(`${base(patientId)}/actions/${key}/complete/`, {
    method: "POST",
    body: { summary, goal_outcomes: goalOutcomes },
    accessToken,
  });
}
