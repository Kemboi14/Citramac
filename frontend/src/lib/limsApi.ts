import type { OrderClearance } from "./orderPaymentApi";
import { apiRequest } from "./apiClient";

// Mirrors apps/lims serializers — docs/07-CLINICAL-MODULES-SPEC.md §7.4.

export interface LoincCode {
  code: string;
  description: string;
}

export function searchLoinc(accessToken: string, query: string) {
  return apiRequest<LoincCode[]>(`/terminology/loinc/search/?q=${encodeURIComponent(query)}`, {
    accessToken,
  });
}

export interface LabOrder {
  id: string;
  encounter: string;
  loinc_code: string;
  status: string;
  ordered_at: string;
  /** R4 request-priority code (served value set "lab-order-priority"). */
  priority: string;
  reason: string;
  cancelled_at?: string | null;
  cancel_reason?: string;
  /** Whether the sample may be collected yet (apps/billing/gate.py). */
  payment: OrderClearance;
}

export function getLabOrder(accessToken: string, id: string) {
  return apiRequest<LabOrder>(`/lab/orders/${id}/`, { accessToken });
}

export function createLabOrder(
  accessToken: string,
  encounterId: string,
  loincCode: string,
  extra: { priority?: string; reason?: string } = {},
) {
  return apiRequest<LabOrder>("/lab/orders/", {
    method: "POST",
    body: { encounter: encounterId, loinc_code: loincCode, ...extra },
    accessToken,
  });
}

/** Cancel an order that has no result yet (R4 ServiceRequest revoked). */
export function cancelLabOrder(accessToken: string, orderId: string, reason: string) {
  return apiRequest<LabOrder & { charge_invoiced: boolean }>(`/lab/orders/${orderId}/cancel/`, {
    method: "POST",
    body: { reason },
    accessToken,
  });
}

export interface LabSpecimen {
  id: string;
  lab_order: string;
  barcode: string;
  specimen_type: string;
  collected_at: string;
  rejected_reason?: string;
  rejected_note?: string;
  rejected_at?: string | null;
}

/** The sample can't be used; `reason` is a code of the served
 * "specimen-reject-reason" value set (HL7 v2 table 0490). */
export function rejectSpecimen(accessToken: string, specimenId: string, reason: string, note = "") {
  return apiRequest<LabSpecimen>(`/lab/specimens/${specimenId}/reject/`, {
    method: "POST",
    body: { reason, note },
    accessToken,
  });
}

export function collectSpecimen(accessToken: string, labOrderId: string, specimenType: string) {
  return apiRequest<LabSpecimen>("/lab/specimens/", {
    method: "POST",
    body: { lab_order: labOrderId, specimen_type: specimenType },
    accessToken,
  });
}

export interface LabResult {
  id: string;
  lab_order: string;
  specimen: string | null;
  result_value?: string;
  unit?: string;
  reference_range?: string;
  is_abnormal?: boolean;
  interpretation?: "" | "NORMAL" | "ABNORMAL" | "CRITICAL";
  recorded_by?: string | null;
  is_validated: boolean;
  validated_at?: string | null;
  /** The validated result this one corrects. */
  supersedes?: string | null;
  correction_reason?: string;
  superseded_by?: string | null;
}

export type ResultFlag = "NORMAL" | "ABNORMAL" | "CRITICAL";

export function recordLabResult(
  accessToken: string,
  labOrderId: string,
  specimenId: string,
  payload: {
    result_value: string;
    unit: string;
    reference_range: string;
    interpretation: ResultFlag;
  },
) {
  return apiRequest<LabResult>("/lab/results/", {
    method: "POST",
    body: { lab_order: labOrderId, specimen: specimenId, ...payload },
    accessToken,
  });
}

export function validateLabResult(accessToken: string, resultId: string) {
  return apiRequest<LabResult>(`/lab/results/${resultId}/validate/`, {
    method: "POST",
    accessToken,
  });
}

/** A corrected result superseding a validated one; validated again. */
export function correctLabResult(
  accessToken: string,
  resultId: string,
  payload: {
    result_value: string;
    unit: string;
    reference_range: string;
    interpretation: ResultFlag;
    reason: string;
  },
) {
  return apiRequest<LabResult>(`/lab/results/${resultId}/correct/`, {
    method: "POST",
    body: payload,
    accessToken,
  });
}

export interface Paginated<T> {
  count: number;
  results: T[];
}

export function listLabResults(accessToken: string) {
  return apiRequest<Paginated<LabResult>>("/lab/results/", { accessToken });
}
