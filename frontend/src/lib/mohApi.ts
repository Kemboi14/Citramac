import { apiRequest } from "./apiClient";
import type { NacadaSection } from "./mhpExtrasApi";

/** Kenya MOH registers and summaries (backend apps/moh_reporting). */

export interface MohFacility {
  branch_id: string;
  branch_name: string;
  mfl_code: string;
  khis_org_unit_uid: string;
  county: string;
  sub_county: string;
  ward: string;
  facility_level: string;
  missing: string[];
}

export interface MohSettings {
  branches: MohFacility[];
  working_branch: string | null;
}

export type MohGroup = "A" | "B" | "unknown";
export type MohAttendance = "NEW" | "REVISIT" | "";

export interface Moh204Row {
  date: string;
  patient_id: string;
  client_name: string;
  client_number: string;
  sex: string;
  age: string;
  attendance: MohAttendance;
  attendance_label: string;
  previous_visit: string | null;
  contacts: string[];
  diagnoses: { code: string; label: string }[];
}

export interface Moh240Row {
  date: string;
  lab_number: string;
  client_name: string;
  client_number: string;
  sex: string;
  age: string;
  setting: string;
  test: string;
  priority: string;
  requested_by: string;
  collected_at: string;
  samples_rejected: string[];
  result: string;
  flag: string;
  corrected: boolean;
  validated_at: string;
  turnaround_hours: number | null;
  status: string;
}

export interface MohRegister<Row> {
  form: "204" | "240";
  group: MohGroup | null;
  title: string;
  branch_id: string;
  branch_name: string;
  mfl_code: string;
  missing_facility: string[];
  period_start: string;
  period_end: string;
  rows: Row[];
}

export type MohSummaryStatus = "DRAFT" | "VALIDATED" | "SUBMITTED";
export type MohSummaryCode = "MOH705A" | "MOH705B";

export interface MohSummary {
  id: string;
  branch: string;
  branch_name: string;
  report_code: MohSummaryCode;
  report_title: string;
  period_start: string;
  period_end: string;
  definition: string;
  summary_data: {
    title: string;
    definition_label: string;
    sections: NacadaSection[];
    notes: string[];
  };
  status: MohSummaryStatus;
  compiled_by_name: string;
  compiled_at: string;
  validated_by_name: string;
  validated_at: string | null;
  submitted_by_name: string;
  submitted_at: string | null;
  submitted_on: string | null;
  submission_note: string;
  supersedes: string | null;
  superseded_by_id: string | null;
  amendment_reason: string;
  /** Detail only: the records have changed since this was compiled. */
  differs_from_records?: boolean;
}

function query(params: Record<string, string | undefined>) {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) if (value) search.set(key, value);
  const text = search.toString();
  return text ? `?${text}` : "";
}

export function getMohSettings(accessToken: string) {
  return apiRequest<MohSettings>("/moh/settings/", { accessToken });
}

export function getRegister204(
  accessToken: string,
  params: { month: string; branch?: string; group: MohGroup },
) {
  return apiRequest<MohRegister<Moh204Row>>(`/moh/registers/204/${query(params)}`, {
    accessToken,
  });
}

export function getRegister240(accessToken: string, params: { month: string; branch?: string }) {
  return apiRequest<MohRegister<Moh240Row>>(`/moh/registers/240/${query(params)}`, {
    accessToken,
  });
}

/** Print endpoint for DocumentActions (Preview / PDF only — registers name clients). */
export function registerPrintPath(
  form: "204" | "240",
  params: { month: string; branch?: string; group?: MohGroup },
) {
  return `/moh/registers/${form}/print/${query(params)}`;
}

export function recordAttendance(
  accessToken: string,
  body: { patient: string; date: string; branch?: string; attendance: "NEW" | "REVISIT" },
) {
  return apiRequest<{ attendance: string }>("/moh/attendance/", {
    method: "POST",
    body,
    accessToken,
  });
}

export function listMohSummaries(accessToken: string, branch?: string) {
  return apiRequest<MohSummary[]>(`/moh/summaries/${query({ branch })}`, { accessToken });
}

export function getMohSummary(accessToken: string, id: string) {
  return apiRequest<MohSummary>(`/moh/summaries/${id}/`, { accessToken });
}

export function compileMohSummary(
  accessToken: string,
  body: {
    report_code: MohSummaryCode;
    month: string;
    branch?: string;
    amendment_reason?: string;
  },
) {
  return apiRequest<MohSummary>("/moh/summaries/", { method: "POST", body, accessToken });
}

export function validateMohSummary(accessToken: string, id: string) {
  return apiRequest<MohSummary>(`/moh/summaries/${id}/validate/`, {
    method: "POST",
    accessToken,
  });
}

export function submitMohSummary(
  accessToken: string,
  id: string,
  body: { submitted_on: string; submission_note?: string },
) {
  return apiRequest<MohSummary>(`/moh/summaries/${id}/submit/`, {
    method: "POST",
    body,
    accessToken,
  });
}

export function mohSummaryPrintPath(id: string) {
  return `/moh/summaries/${id}/print/`;
}
