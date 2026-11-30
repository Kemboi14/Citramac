import { apiRequest } from "./apiClient";

// Shift handover per client (apps/ipd_ward/handover.py) and the client's day.

export interface ShiftHandover {
  id: string;
  admission: string;
  shift_date: string;
  shift: "DAY" | "NIGHT";
  shift_display: string;
  situation: string;
  background: string;
  assessment: string;
  recommendation: string;
  outgoing: string;
  signed_at: string;
  incoming: string;
  incoming_id: string;
  acknowledged_at: string | null;
  acknowledgement_note: string;
  supersedes: string | null;
  superseded: boolean;
  correction_reason: string;
  can_acknowledge: boolean;
}

export interface HandoverList {
  results: ShiftHandover[];
  receivers: { id: string; name: string }[];
  shifts: { code: "DAY" | "NIGHT"; display: string }[];
  /** The nurse assigned to the next shift, by the shift being handed over. */
  default_incoming?: Record<"DAY" | "NIGHT", string>;
}

export interface HandoverInput {
  shift: "DAY" | "NIGHT";
  shift_date?: string;
  situation: string;
  background: string;
  assessment: string;
  recommendation: string;
  incoming: string;
  correction_reason?: string;
}

export interface ShiftNurse {
  id: string;
  shift_date: string;
  shift: "DAY" | "NIGHT";
  shift_display: string;
  nurse_id: string;
  nurse: string;
  assigned_at: string;
}

export interface WardActivity {
  id: string;
  scheduled_for: string;
  activity: string;
  activity_display: string;
  detail: string;
  assignee_id: string;
  assignee: string;
  care_plan_action: string;
  care_plan_title: string;
  status: "SCHEDULED" | "DONE" | "NOT_DONE" | "CANCELLED";
  status_display: string;
  status_reason: string;
  status_by: string;
  status_at: string | null;
  mine: boolean;
}

export interface AdmissionDay {
  medicines: { id: string; at: string; what: string; status: string }[];
  sessions: { id: string; at: string; what: string; with: string; status: string }[];
  actions: { key: string; title: string; responsible: string; status: string }[];
  activities: WardActivity[];
  nurses: ShiftNurse[];
}

export const listHandovers = (accessToken: string, admissionId: string) =>
  apiRequest<HandoverList>(`/ipd/admissions/${admissionId}/handovers/`, { accessToken });

export const signHandover = (accessToken: string, admissionId: string, body: HandoverInput) =>
  apiRequest<ShiftHandover>(`/ipd/admissions/${admissionId}/handovers/`, {
    method: "POST",
    body,
    accessToken,
  });

export const acknowledgeHandover = (accessToken: string, handoverId: string, note: string) =>
  apiRequest<ShiftHandover>(`/ipd/handovers/${handoverId}/acknowledge/`, {
    method: "POST",
    body: { note },
    accessToken,
  });

export const getAdmissionDay = (accessToken: string, admissionId: string) =>
  apiRequest<AdmissionDay>(`/ipd/admissions/${admissionId}/today/`, { accessToken });

export const listShiftNurses = (accessToken: string, admissionId: string) =>
  apiRequest<{ results: ShiftNurse[]; staff: { id: string; name: string }[] }>(
    `/ipd/admissions/${admissionId}/shift-nurse/`,
    { accessToken },
  );

export const assignShiftNurse = (
  accessToken: string,
  admissionId: string,
  body: { shift: "DAY" | "NIGHT"; nurse: string; shift_date?: string },
) =>
  apiRequest<ShiftNurse>(`/ipd/admissions/${admissionId}/shift-nurse/`, {
    method: "POST",
    body,
    accessToken,
  });

export const scheduleWardActivity = (
  accessToken: string,
  admissionId: string,
  body: {
    activity: string;
    scheduled_for: string;
    assignee: string;
    detail?: string;
    care_plan_action?: string;
  },
) =>
  apiRequest<WardActivity>(`/ipd/admissions/${admissionId}/activities/`, {
    method: "POST",
    body,
    accessToken,
  });

export const setWardActivityStatus = (
  accessToken: string,
  activityId: string,
  body: { status: "DONE" | "NOT_DONE" | "CANCELLED"; reason?: string },
) =>
  apiRequest<WardActivity>(`/ipd/activities/${activityId}/status/`, {
    method: "POST",
    body,
    accessToken,
  });
