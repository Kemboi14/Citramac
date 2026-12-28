import type { DrugKind } from "./pharmacyApi";
import type { OrderClearance } from "./orderPaymentApi";
import { apiRequest } from "./apiClient";
import type { LegalBanner } from "./legalStatusApi";
import type { NacadaSummary } from "./mhpExtrasApi";

// Mirrors backend/apps/care_pathway (views.py) — docs/15-CLINICAL-WORKSPACE-V3.md.
// Every clinical screen of the approved 2026-10-07 mockup reads/writes here.
// Nothing in this module touches browser storage (guide.md §5).

export type Priority = "RED" | "ORANGE" | "YELLOW" | "GREEN";
export type PriorityOrBlank = Priority | "";
export type TriageStatus =
  "AWAITING" | "IN_TRIAGE" | "COMPLETED" | "RECHECK_COMPLETED" | "RECHECK_DUE" | "ENDED_UNSIGNED";
export type IdentityStatus = "IDENTIFIED" | "UNIDENTIFIED" | "UNKNOWN";

export const PRIORITY_LABEL: Record<Priority, string> = {
  RED: "Emergency",
  ORANGE: "Urgent",
  YELLOW: "Priority",
  GREEN: "Routine",
};

// ── Served value sets ──

export interface ValueSetConcept {
  code: string;
  display: string;
}
export interface ValueSet {
  title: string;
  version: string;
  concepts: ValueSetConcept[];
}

export function getValueSets(accessToken: string, ids: string[]) {
  const query = ids.length ? `?ids=${encodeURIComponent(ids.join(","))}` : "";
  return apiRequest<Record<string, ValueSet>>(`/care/valuesets/${query}`, { accessToken });
}

// ── Registration ──

export interface PatientAddressRow {
  id: string;
  purpose: "RESIDENTIAL" | "POSTAL";
  format: "LOCAL" | "INTERNATIONAL";
  po_box_number: string;
  street_name: string;
  street_number: string;
  unit: string;
  building_name: string;
  city: string;
  county: string;
  region: string;
  postal_code: string;
  country_code: string;
  country_name: string;
}

export type PatientAddressInput = Omit<PatientAddressRow, "id">;

export interface AddressConfiguration {
  counties: string[];
  /** Assigned ISO 3166-1 alpha-2 codes the server accepts. */
  countries: string[];
  country_rules: Record<string, { region_required: boolean; postal_code_required: boolean }>;
  kenya_country: { code: string; name: string };
}

export function getAddressConfiguration(accessToken: string) {
  return apiRequest<AddressConfiguration>("/care/address-config/", { accessToken });
}

export interface RegistrationRow {
  id: string;
  name: string;
  /** The client has an open episode of care (administrative, not clinical). */
  in_care?: boolean;
  identity_status: IdentityStatus;
  identity_label: string;
  identity_description: string;
  citramac_number: string;
  first_name: string;
  middle_other_names: string;
  last_name: string;
  preferred_name: string;
  pronouns: string;
  date_of_birth: string | null;
  estimated_age: number | null;
  age: number | null;
  sex: string;
  phone: string;
  next_of_kin: string;
  next_of_kin_relationship: string;
  next_of_kin_phone: string;
  next_of_kin_relationship_detail?: string;
  next_of_kin_is_guardian?: boolean;
  guardian_legal_status?: string;
  next_of_kin_may_be_informed?: boolean;
  next_of_kin_is_power_of_attorney?: boolean;
  referral_source: string;
  /** A temporary (unidentified / unknown) record awaiting identity resolution. */
  is_temporary: boolean;
  emergency_arrival: EmergencyArrival | null;
  marital_status: string;
  employment_status: string;
  occupation: string;
  living_with_disability: string;
  disability_details: string;
  address: string;
  address_format?: AddressFormat | "";
  po_box?: string;
  postal_code?: string;
  town?: string;
  county?: string;
  street?: string;
  unit?: string;
  city?: string;
  state_province?: string;
  country?: string;
  address_line_2: string;
  address_city: string;
  address_region: string;
  address_postal_code: string;
  address_country: string;
  addresses?: PatientAddressRow[];
  next_of_kin_poa_verified: boolean;
  next_of_kin_poa_verified_at?: string | null;
  next_of_kin_poa_verified_by?: string;
  next_of_kin_poa_attachment_id: string;
  next_of_kin_poa_attachment_name: string;
  id_document_type: string;
  id_document_number: string;
  preferred_language: string;
  interpreter: string;
  allergy_status: string;
  allergy_details: string;
  payer: string;
  insurer?: string;
  insurer_name?: string;
  identifiers?: { kind: string; value: string; superseded: boolean }[];
}

/** What the desk recorded when a temporary record arrived (registration only). */
export interface EmergencyArrival {
  arrival_at: string | null;
  found_location: string;
  arrival_referral_info: string;
  identification_notes: string;
  brought_by: { name: string; relationship: string; phone: string } | null;
}

/** Kenya (PO Box, town, county) or international (street, city, country). */
export type AddressFormat = "LOCAL" | "INTERNATIONAL";

/** Identity and social details sent by a registration or an identity resolution. */
export interface IdentityDetails {
  first_name?: string;
  last_name?: string;
  middle_other_names?: string;
  preferred_name?: string;
  pronouns?: string;
  date_of_birth?: string;
  estimated_age?: number | null;
  sex?: string;
  phone?: string;
  /** One line; the server composes it from the parts when a format is sent. */
  address?: string;
  /** "" clears the format (no fixed abode). */
  address_format?: AddressFormat | "";
  po_box?: string;
  postal_code?: string;
  town?: string;
  county?: string;
  street?: string;
  unit?: string;
  city?: string;
  state_province?: string;
  country?: string;
  address_line_2?: string;
  address_city?: string;
  address_region?: string;
  address_postal_code?: string;
  address_country?: string;
  addresses?: PatientAddressInput[];
  id_document_type?: string;
  id_document_number?: string;
  unhcr_number?: string;
  sha_member_number?: string;
  preferred_language?: string;
  interpreter?: string;
  living_with_disability?: string;
  disability_details?: string;
  employment_status?: string;
  occupation?: string;
  marital_status?: string;
}

export type ConsentDecision = "NOT_ASKED" | "YES" | "NO" | "RESTRICTED";

export interface HieConsentPayload {
  general?: ConsentDecision;
  mental_health?: ConsentDecision;
  substance_use?: ConsentDecision;
  family?: ConsentDecision;
}

export interface DuplicateMatch {
  match: "exact" | "probable";
  reason: string;
  client: RegistrationRow;
}

/** An exact identifier match at a branch this user can't see: where the client
 * is registered, and nothing about them. They can be brought into this branch. */
export interface RegisteredElsewhere {
  patient_id: string;
  identifier_kind: string;
  identifier_value: string;
  branch: string;
  reason: string;
}

export function checkRegistrationDuplicates(
  accessToken: string,
  payload: {
    full_name?: string;
    first_name?: string;
    last_name?: string;
    date_of_birth?: string;
    sex?: string;
    phone?: string;
    id_document_type?: string;
    id_document_number?: string;
    unhcr_number?: string;
    sha_member_number?: string;
    /** A temporary record being identified: only identified clients are offered. */
    exclude_patient_id?: string;
  },
) {
  return apiRequest<{ matches: DuplicateMatch[]; elsewhere: RegisteredElsewhere[] }>(
    "/care/registrations/duplicate-check/",
    { method: "POST", body: payload, accessToken },
  );
}

/** Bring a client registered at another branch into the working branch, by the
 * identifier they hold and a reason. Returns their registration row. */
export function bringClientIntoBranch(
  accessToken: string,
  payload: { kind: string; value: string; reason: string },
) {
  return apiRequest<RegistrationRow>("/care/registrations/bring-to-branch/", {
    method: "POST",
    body: payload,
    accessToken,
  });
}

/** A returning client arrives: open a new episode of care and its triage from
 * Registration search (Front Desk may), without editing their details. */
export function startEpisodeFromRegistration(
  accessToken: string,
  patientId: string,
  clientRequestId: string,
) {
  return apiRequest<{
    triage_encounter_id: string;
    patient_id: string;
    episode_started: boolean;
    open_triage: boolean;
  }>(`/care/registration/${patientId}/new-episode/`, {
    method: "POST",
    body: { client_request_id: clientRequestId },
    accessToken,
  });
}

export function searchRegistrations(accessToken: string, q: string) {
  return apiRequest<{ results: RegistrationRow[] }>(
    `/care/registration/search/?q=${encodeURIComponent(q)}`,
    { accessToken },
  );
}

export interface RegistrationPayload extends IdentityDetails {
  client_request_id: string;
  patient_id?: string;
  identity_status: IdentityStatus;
  /** Older single-field name; still accepted by the API. */
  full_name?: string;
  description?: string;
  next_of_kin_name?: string;
  next_of_kin_phone?: string;
  next_of_kin_relationship?: string;
  next_of_kin_is_guardian?: boolean;
  guardian_legal_status?: string;
  next_of_kin_may_be_informed?: boolean;
  next_of_kin_is_power_of_attorney?: boolean;
  /** The words beside "Other" (pastor, employer, colleague…). */
  next_of_kin_relationship_detail?: string;
  /** Recorded against the facility's active data-sharing wording, looked up by the server. */
  hie_consent?: HieConsentPayload;
  /** Agreement to SMS / email about appointments; recorded against the facility's wording. */
  appointment_messages?: { sms: "NOT_ASKED" | "YES" | "NO"; email: "NOT_ASKED" | "YES" | "NO" };
  confirm_new_record?: boolean;
  referral_source?: string;
  allergy_status?: string;
  allergy_details?: string;
  payer?: string;
  insurer?: string;
  reason?: string;
  // Emergency — identity unknown
  apparent_sex?: string;
  found_location?: string;
  arrival_referral_info?: string;
  identification_notes?: string;
  brought_by_name?: string;
  brought_by_relationship?: string;
  brought_by_phone?: string;
  brought_by_id_number?: string;
  brought_by_address?: string;
}

export function registerArrival(accessToken: string, payload: RegistrationPayload) {
  return apiRequest<{ triage_encounter_id: string; patient_id: string; open_triage: boolean }>(
    "/care/registrations/",
    { method: "POST", body: payload, accessToken },
  );
}

export function getRegistration(accessToken: string, patientId: string) {
  return apiRequest<RegistrationRow>(`/care/patients/${patientId}/registration/`, { accessToken });
}

/** Correct an identified client's details in place — no triage encounter is
 * opened. A field sent as "" is cleared; one left out keeps what is on file. */
export function updateRegistration(
  accessToken: string,
  patientId: string,
  payload: Omit<RegistrationPayload, "client_request_id" | "identity_status" | "patient_id">,
) {
  return apiRequest<RegistrationRow>(`/care/patients/${patientId}/registration/`, {
    method: "PATCH",
    body: payload,
    accessToken,
  });
}

export function setPowerOfAttorneyVerified(
  accessToken: string,
  patientId: string,
  verified: boolean,
  attachmentId?: string,
) {
  return apiRequest<RegistrationRow>(`/care/patients/${patientId}/power-of-attorney/`, {
    method: "POST",
    body: { verified, attachment_id: attachmentId },
    accessToken,
  });
}

export function resolveIdentity(
  accessToken: string,
  patientId: string,
  payload: IdentityDetails & {
    next_of_kin_name?: string;
    next_of_kin_phone?: string;
    next_of_kin_relationship?: string;
    next_of_kin_relationship_detail?: string;
    merge_into_patient_id?: string;
    merge_reason?: string;
  },
) {
  return apiRequest<RegistrationRow>(`/care/patients/${patientId}/resolve-identity/`, {
    method: "POST",
    body: payload,
    accessToken,
  });
}

/** A temporary record merged into an identified client (the PatientMerge ledger). */
export type PatientMerge = {
  id: string;
  temporary: { id: string; citramac_number: string; description: string };
  surviving: { id: string; name: string; citramac_number: string };
  merged_by: string;
  merged_at: string | null;
  reason: string;
  records_moved: number;
  reversed: { by: string; at: string | null; reason: string; not_restored: number } | null;
  can_reverse: boolean;
};

export function getPatientMerges(accessToken: string, patientId: string) {
  return apiRequest<{ results: PatientMerge[] }>(`/care/patients/${patientId}/merges/`, {
    accessToken,
  });
}

/** Org Admin: every row the merge moved goes back to the temporary record. */
export function reverseMerge(accessToken: string, mergeId: string, reason: string) {
  return apiRequest<PatientMerge>(`/care/merges/${mergeId}/reverse/`, {
    method: "POST",
    body: { reason },
    accessToken,
  });
}

// ── Triage ──

export interface WorklistRow {
  id: string;
  patient_id: string;
  name: string;
  citramac_number: string;
  /** UHID — the mockup's "MRN". */
  mrn: string;
  setting: "INPATIENT" | "OUTPATIENT";
  status: TriageStatus;
  status_label: string;
  due_at: string;
  is_overdue: boolean;
  /** v4: a re-check past due for a RED / ORANGE client ("Re-triage OVERDUE"). */
  recheck_overdue?: boolean;
  wait_minutes: number;
  visit_number: number;
  triage_version: number;
  last_triaged_at: string | null;
  priority: PriorityOrBlank;
}

export function getTriageWorklist(accessToken: string) {
  return apiRequest<{ results: WorklistRow[]; overdue_count: number }>("/care/triage/worklist/", {
    accessToken,
  });
}

/** Answers keyed by stable item code (see backend triage_rules.DEFAULT_ANSWERS). */
export type TriageAnswers = Record<string, string | string[]>;

/** [finding/alert, current status, source] — v4 signed rows add [time, recorded by] (AT-20). */
export type FindingRow = [string, string, string, string?, string?];

export interface TriageEvaluation {
  rules_version: string;
  priority: Priority;
  ready: boolean;
  recommendation: string;
  summary_priority: Priority | "pending";
  reasons: string;
  alerts: { code: string; label: string }[];
  findings: FindingRow[];
  /** Section letters whose trigger callout should show: d, e, f, g, h, i. */
  triggers: string[];
  unanswered: string[];
  unresolved: string[];
}

export interface TriageAssessmentRecord {
  id: string;
  version: number;
  status: "IN_PROGRESS" | "COMPLETED";
  answers: TriageAnswers;
  findings: FindingRow[];
  alerts: { code: string; label: string }[];
  recommendation: string;
  recommendation_reasons: string;
  final_priority: PriorityOrBlank;
  decision: "CONFIRM" | "OVERRIDE" | "";
  override_reason: string;
  /** Version 2+: why the earlier signed version was re-done. */
  retriage_reason?: string;
  rules_version: string;
  tasks: { action_label: string; owner: string; status: string; created_at: string }[];
  draft_saved_at: string | null;
  signed_at: string | null;
  signed_by: string;
}

export interface CareTask {
  id: string;
  action_code: string;
  action_label: string;
  action_detail?: string;
  owner: string;
  /** The named person the task is assigned to (user id); older tasks may have none. */
  assignee?: string | null;
  status: "INITIATED" | "PENDING" | "COMPLETED";
  created_at: string;
  created_by_name: string;
  /** Triage v4 timed tasks (TRIAGE_CALLBACK, PEP_EC_DECISION, DUTY_TO_PROTECT). */
  focus_type?: string;
  due_at?: string | null;
  priority?: string;
  triage_priority?: PriorityOrBlank;
  /** A psychiatric review's outcome (`psychiatric-review-outcome` code). */
  outcome?: string;
  outcome_note?: string;
  completed_at?: string | null;
  /** The care-plan action this task belongs to (its title), if any. */
  care_plan_action?: string | null;
  /** This person's part in that action: its responsible clinician, or taking part. */
  care_plan_role?: "lead" | "taking_part" | null;
}

export type ObservationStatus = "NOT_REPEATED" | "MEASURED" | "NOT_MEASURED";
export interface RecheckObservations {
  [key: string]: { value: string; status: ObservationStatus };
}

export interface RecheckRecord {
  id: string;
  version: number;
  status: "IN_PROGRESS" | "COMPLETED";
  change_since_last_check: string;
  distress_behaviour: string;
  observations: RecheckObservations;
  note: string;
  draft_saved_at: string | null;
  signed_at: string | null;
  signed_by: string;
}

export interface TriageEncounterDetail {
  id: string;
  patient_id: string;
  episode_id: string;
  status: TriageStatus;
  status_label: string;
  visit_number: number;
  arrival_at: string;
  due_at: string;
  wait_minutes: number;
  presenting_concern: string;
  referral_source: string;
  priority: PriorityOrBlank;
  triage_version: number;
  last_triaged_at: string | null;
  last_triaged_by: string;
  next_recheck_at: string | null;
  triage_started_at: string | null;
  clinician: string;
  tenant_location: string;
  defaults: TriageAnswers;
  /** "v5" for new / in-progress triages; "v4" / "v3" for a record signed under those rules. */
  schema?: "v3" | "v4" | "v5";
  draft: TriageAssessmentRecord | null;
  signed: TriageAssessmentRecord | null;
  evaluation: TriageEvaluation;
  tasks: CareTask[];
  recheck_draft: RecheckRecord | null;
  rechecks: RecheckRecord[];
  /** Every signed version of this triage, newest first. */
  versions: {
    id: string;
    version: number;
    final_priority: PriorityOrBlank;
    signed_at: string | null;
    signed_by: string;
    retriage_reason: string;
  }[];
  /** Why the signed triage is being re-done (while a re-triage is open). */
  retriage_reason: string;
}

/** One arrival's triage, for the client's list of triages. */
export interface ClientTriageRow {
  id: string;
  arrival_at: string;
  status: TriageStatus;
  status_label: string;
  presenting_concern: string;
  priority: PriorityOrBlank;
  signed_at: string | null;
  signed_by: string;
  versions: number;
  rechecks: number;
  in_progress: boolean;
  /** False while an awaiting triage has nothing recorded: the button reads "Start". */
  started?: boolean;
}

export function listClientTriages(accessToken: string, patientId: string) {
  return apiRequest<{ results: ClientTriageRow[] }>(`/care/clients/${patientId}/triages/`, {
    accessToken,
  });
}

/** Stop a triage that was never signed, with the reason (it becomes Ended unsigned). */
export function endUnsignedTriage(
  accessToken: string,
  patientId: string,
  triageId: string,
  reason: string,
) {
  return apiRequest<{ id: string; status: string }>(
    `/care/clients/${patientId}/triages/${triageId}/end/`,
    { method: "POST", body: { reason }, accessToken },
  );
}

/** A new triage (new arrival) for a registered client, without re-registering.
 * Returns the triage already open for them, if any. */
export function startNewTriage(accessToken: string, patientId: string, clientRequestId: string) {
  return apiRequest<{ id: string }>(`/care/clients/${patientId}/triages/`, {
    method: "POST",
    body: { client_request_id: clientRequestId },
    accessToken,
  });
}

export function getTriageEncounter(accessToken: string, id: string) {
  return apiRequest<TriageEncounterDetail>(`/care/triage/${id}/`, { accessToken });
}

export function startTriage(accessToken: string, id: string) {
  return apiRequest<{ status: TriageStatus }>(`/care/triage/${id}/start/`, {
    method: "POST",
    accessToken,
  });
}

export function saveTriageDraft(accessToken: string, id: string, answers: TriageAnswers) {
  return apiRequest<{ draft_saved_at: string; evaluation: TriageEvaluation }>(
    `/care/triage/${id}/draft/`,
    { method: "PUT", body: { answers }, accessToken },
  );
}

/** Section H referral: a facility's official name from the DHA Facility Registry. */
export function lookupTriageFacility(accessToken: string, id: string, frCode: string) {
  return apiRequest<{ match: { fr_code: string; official_name: string } | null }>(
    `/care/triage/${id}/facility-lookup/?fr_code=${encodeURIComponent(frCode)}`,
    { accessToken },
  );
}

export function evaluateTriage(accessToken: string, id: string, answers: TriageAnswers) {
  return apiRequest<TriageEvaluation>(`/care/triage/${id}/evaluate/`, {
    method: "POST",
    body: { answers },
    accessToken,
  });
}

export function signTriage(
  accessToken: string,
  id: string,
  payload: {
    answers: TriageAnswers;
    decision: "CONFIRM" | "OVERRIDE";
    final_priority: PriorityOrBlank;
    override_reason?: string;
    /** {task focus: user id} — a named person for each task the signature raises. */
    task_assignees?: Record<string, string>;
  },
) {
  return apiRequest<TriageAssessmentRecord>(`/care/triage/${id}/sign/`, {
    method: "POST",
    body: payload,
    accessToken,
  });
}

export function registerTriageTasks(
  accessToken: string,
  id: string,
  payload: {
    /** `assignees`: one or more user ids; the first is the lead. */
    tasks: { action: string; assignees: string[]; detail?: string }[];
    status: CareTask["status"];
    schema?: "v3" | "v4" | "v5";
  },
) {
  return apiRequest<CareTask[]>(`/care/triage/${id}/tasks/`, {
    method: "POST",
    body: payload,
    accessToken,
  });
}

export interface TaskPerson {
  id: string;
  name: string;
}

export interface IntakeRiskTaskAction {
  code: string;
  label: string;
  people: TaskPerson[];
}

/** Eligible, branch-scoped clinicians for the selected intake follow-up actions. */
export function getIntakeTaskAssignees(
  accessToken: string,
  patientId: string,
  actionCodes: string[],
) {
  const actions = encodeURIComponent([...new Set(actionCodes)].join(","));
  return apiRequest<{ actions: IntakeRiskTaskAction[] }>(
    `/care/clients/${patientId}/intake/task-assignees/?actions=${actions}`,
    { accessToken },
  );
}

/** Who a triage task can be assigned to: named clinical staff. With a triage
 * id, only staff who can open that triage's branch. */
export function getTaskOwners(accessToken: string, triageId?: string) {
  const query = triageId ? `?triage=${encodeURIComponent(triageId)}` : "";
  return apiRequest<{
    people: TaskPerson[];
    /** With a triage: who may lead each action that needs a scope of practice. */
    lead_scope?: Record<string, string[]>;
  }>(`/care/task-owners/${query}`, { accessToken });
}

/** Complete a psychiatric review with its coded outcome (and an optional note). */
export function completePsychiatricReview(
  accessToken: string,
  id: string,
  outcome: string,
  outcomeNote: string,
) {
  return apiRequest<CareTask>(`/care/tasks/${id}/`, {
    method: "PATCH",
    body: { status: "COMPLETED", outcome, outcome_note: outcomeNote },
    accessToken,
  });
}

export interface RecheckPayload {
  change_since_last_check: string;
  distress_behaviour: string;
  observations: RecheckObservations;
  note: string;
}

export function saveRecheckDraft(accessToken: string, id: string, payload: RecheckPayload) {
  return apiRequest<RecheckRecord>(`/care/triage/${id}/recheck/draft/`, {
    method: "PUT",
    body: payload,
    accessToken,
  });
}

export function signRecheck(accessToken: string, id: string, payload: RecheckPayload) {
  return apiRequest<RecheckRecord>(`/care/triage/${id}/recheck/sign/`, {
    method: "POST",
    body: payload,
    accessToken,
  });
}

export function requestFullRetriage(accessToken: string, id: string, reason = "") {
  return apiRequest<{ status: TriageStatus }>(`/care/triage/${id}/full-retriage/`, {
    body: { reason },
    method: "POST",
    accessToken,
  });
}

export function openPsychiatryReview(accessToken: string, triageEncounterId: string) {
  return apiRequest<{ patient_id: string; psychiatry_encounter_id: string }>(
    `/care/triage/${triageEncounterId}/open-review/`,
    { method: "POST", accessToken },
  );
}

// ── Psychiatry queue & documents ──

export interface PsychiatryQueueRow {
  id: string;
  patient_id: string;
  name: string;
  citramac_number: string;
  mrn: string;
  priority: Priority;
  presenting_concern: string;
  signed_at: string;
  signed_by: string;
  review_started_at: string | null;
  wait_minutes: number | null;
  target_minutes: number | null;
  over_target: boolean;
  /** The psychiatric review raised by withdrawal (triage spec item 10), if any. */
  withdrawal_review: WithdrawalReview | null;
  /** General psychiatric review requested from the v5 triage action list, if any. */
  triage_review: WithdrawalReview | null;
  age: number | null;
  sex: string;
  /** Active clinical alert labels. */
  alerts: string[];
  /** Who is responsible: a person, else the team the triage tasks went to. */
  owner: { id: string; name: string } | null;
  team: string;
}

export interface WithdrawalReview {
  id: string;
  label: string;
  status: CareTask["status"];
  priority: string;
  triage_priority?: PriorityOrBlank;
  outcome: string;
  outcome_label: string;
  outcome_note: string;
  completed_at: string | null;
  /** Completed only with a coded outcome (the withdrawal review). */
  needs_outcome?: boolean;
}

export function getPsychiatryQueue(accessToken: string) {
  return apiRequest<{ results: PsychiatryQueueRow[] }>("/care/psychiatry/queue/", { accessToken });
}

// ── Psychiatry assessment module ──

export type PsychiatryFormat = "FREE_TEXT" | "STRUCTURED";

export interface PsychiatryCandidate {
  patient_id: string;
  name: string;
  citramac_number: string;
  mrn: string;
  age: number | null;
  sex: string;
  priority: Priority | "";
  episode_id: string;
  presenting_concern: string;
  last_triaged_at: string | null;
  intake_complete: boolean;
  intake_signed_at: string | null;
  suggested: boolean;
  suggested_reason: string;
  review: WithdrawalReview | null;
  assessment_id: string | null;
  assessment_status: "DRAFT" | "SIGNED" | "";
  assessment_format: PsychiatryFormat | "";
  assessment_updated_at: string | null;
  assessment_signed_at: string | null;
  next_scheduled_session: {
    id: string;
    scheduled_for: string;
    appointment_type: string;
    status: string;
    mode: string;
    duration_minutes: number;
    provider_name: string;
    /** "" when no session is booked. */
    due_state: "OVERDUE" | "TODAY" | "TOMORROW" | "UPCOMING" | "";
    days_until: number | null;
  } | null;
  alerts: string[];
}

export function getPsychiatryCandidates(accessToken: string) {
  return apiRequest<{ results: PsychiatryCandidate[] }>("/care/psychiatry/clients/", {
    accessToken,
  });
}

export interface PsychiatryScheduleActivity {
  id: string;
  /** The catalogue key this activity was created from (e.g. `psych_review`). */
  action_key: string;
  title: string;
  goal: string;
  module: string;
  status: CarePlanActivity["status"];
  status_display: string;
  available_to_psychiatry: boolean;
  created_at: string | null;
  created_by: string;
  due_at: string | null;
  /** The Interventions module this action is delivered in. */
  open_module: string;
  deliveries: {
    id: string;
    performed_at: string | null;
    provider: string;
    intervention: string;
    module: string;
    completes_activity: boolean;
  }[];
}

export interface PsychiatryScheduledSession {
  id: string;
  care_plan_activity_id: string;
  activity_title: string;
  scheduled_for: string;
  duration_minutes: number;
  mode: "IN_PERSON" | "PHONE" | "VIDEO";
  status: string;
  notes: string;
  provider_name: string;
}

export interface PsychiatryPlanSchedule {
  plan: {
    id: string;
    goals: string;
    confirmed: boolean;
    activities: PsychiatryScheduleActivity[];
  } | null;
  scheduled_sessions: PsychiatryScheduledSession[];
}

export function getPsychiatryPlanSchedule(accessToken: string, patientId: string) {
  return apiRequest<PsychiatryPlanSchedule>(`/care/clients/${patientId}/psychiatry/schedule/`, {
    accessToken,
  });
}

export function schedulePsychiatrySession(
  accessToken: string,
  patientId: string,
  payload: {
    care_plan_activity: string;
    scheduled_for: string;
    duration_minutes: number;
    mode: "IN_PERSON" | "PHONE" | "VIDEO";
    notes: string;
    client_request_id: string;
  },
) {
  return apiRequest<PsychiatryPlanSchedule>(`/care/clients/${patientId}/psychiatry/schedule/`, {
    method: "POST",
    body: payload,
    accessToken,
  });
}

export interface PsychotherapyScheduleActivity {
  id: string;
  action_key: string;
  title: string;
  goal: string;
  module: string;
  status: CarePlanActivity["status"];
  status_display: string;
  available_to_psychotherapy: boolean;
}

export interface PsychotherapyScheduledSession {
  id: string;
  /** Null when the session was booked without a planned action. */
  care_plan_activity_id: string | null;
  activity_title: string;
  appointment_type: string;
  scheduled_for: string;
  duration_minutes: number;
  mode: "IN_PERSON" | "PHONE" | "VIDEO";
  status: string;
  notes: string;
  provider_name: string;
}

export interface PsychotherapyPlanSchedule {
  plan: {
    id: string;
    goals: string;
    confirmed: boolean;
    activities: PsychotherapyScheduleActivity[];
  } | null;
  scheduled_sessions: PsychotherapyScheduledSession[];
  /** The next session the care plan calls for, when none is booked. */
  suggested_next: { scheduled_for: string; care_plan_activity_id: string; reason: string } | null;
}

export function getPsychotherapyPlanSchedule(accessToken: string, patientId: string) {
  return apiRequest<PsychotherapyPlanSchedule>(
    `/care/clients/${patientId}/psychotherapy/schedule/`,
    {
      accessToken,
    },
  );
}

export function schedulePsychotherapySession(
  accessToken: string,
  patientId: string,
  payload: {
    care_plan_activity: string;
    scheduled_for: string;
    duration_minutes: number;
    mode: "IN_PERSON" | "PHONE" | "VIDEO";
    notes: string;
    client_request_id: string;
    appointment_type?: string;
  },
) {
  return apiRequest<PsychotherapyPlanSchedule>(
    `/care/clients/${patientId}/psychotherapy/schedule/`,
    {
      method: "POST",
      body: payload,
      accessToken,
    },
  );
}
/** Structured MSE shape shared with the intake (INT-16): domain codes plus notes.
 * Free-text MSE is stored as a single `free_text` narrative for the psychiatry module.
 */
export interface PsychiatryMse {
  findings?: Record<string, string[]>;
  free_text?: string;
  summary?: string;
  [key: string]: unknown;
}

export interface PsychiatryAssessment {
  id: string;
  status: "DRAFT" | "SIGNED";
  format: PsychiatryFormat;
  free_text: string;
  structured: Record<string, unknown>;
  text: string;
  author: string;
  created_at: string;
  updated_at: string;
  signed_at: string | null;
  can_edit: boolean;
  /** Set when this draft amends a signed assessment. */
  amends: PsychiatryAmendsRef | null;
}

export interface PsychiatryAmendsRef {
  id: string;
  signed_at: string | null;
  author: string;
  reason: string;
}

export interface PsychiatryCompleted {
  id: string;
  author: string;
  signed_at: string | null;
  amends: PsychiatryAmendsRef | null;
  amended_by: { id: string; signed_at: string | null; author: string }[];
  format: PsychiatryFormat;
  free_text: string;
  structured: Record<string, unknown>;
  mse: PsychiatryMse;
  sections: { key: string; title: string; items: { label: string; text: string }[] }[];
  diagnoses: { code: string; display: string; verification: string; primary: boolean }[];
  medications: {
    drug: string;
    dose: string;
    route: string;
    frequency: string;
    duration: string;
    prn: boolean;
    indication: string;
    prescribed_by: string;
    prescribed_at: string | null;
  }[];
}

export interface PsychiatryWorkspace {
  patient_id: string;
  encounter_id: string;
  episode_id: string | null;
  assessment: PsychiatryAssessment | null;
  carried_forward_presenting_concern: { text: string; source: "triage" | "intake" } | null;
  mse: PsychiatryMse;
  /** Every signed assessment, newest first, section by section. */
  history: PsychiatryCompleted[];
  review: WithdrawalReview | null;
  /** An open withdrawal review: answered on signing with a coded outcome. */
  withdrawal_review: WithdrawalReview | null;
  review_outcomes: { code: string; label: string }[];
  /** The latest signed assessment, section by section, for the read view. */
  completed: PsychiatryCompleted | null;
}

export interface PsychiatrySaveBody {
  format: PsychiatryFormat;
  free_text: string;
  structured: Record<string, unknown>;
  mse: PsychiatryMse;
  /** A new draft that amends this signed assessment; the signed one never changes. */
  amends?: string;
  amend_reason?: string;
  /** Signing only: the open withdrawal review's coded outcome. */
  review_outcome?: string;
  review_outcome_note?: string;
  /** Signing only: the draft being signed, so a second click is refused. */
  draft_id?: string;
}

/** Opens or resumes the psychiatric assessment (idempotent). */
export function openPsychiatryAssessment(accessToken: string, patientId: string) {
  return apiRequest<PsychiatryWorkspace>(`/care/clients/${patientId}/psychiatry/`, {
    method: "POST",
    accessToken,
  });
}

export function savePsychiatryAssessment(
  accessToken: string,
  patientId: string,
  body: PsychiatrySaveBody,
) {
  return apiRequest<PsychiatryWorkspace>(`/care/clients/${patientId}/psychiatry/`, {
    method: "PUT",
    body,
    accessToken,
  });
}

export function signPsychiatryAssessment(
  accessToken: string,
  patientId: string,
  body: PsychiatrySaveBody,
) {
  return apiRequest<PsychiatryWorkspace>(`/care/clients/${patientId}/psychiatry/sign/`, {
    method: "POST",
    body,
    accessToken,
  });
}

export interface SignedDocumentRow {
  id: string;
  document: string;
  triage_encounter_id: string;
  patient_id: string;
  name: string;
  citramac_number: string;
  mrn: string;
  priority: Priority;
  version: number;
  signed_at: string;
  signed_by: string;
}

export function getSignedDocuments(accessToken: string, patientId?: string) {
  const query = patientId ? `?patient=${patientId}` : "";
  return apiRequest<{ results: SignedDocumentRow[] }>(`/care/documents/${query}`, { accessToken });
}

export function getSignedAssessment(accessToken: string, id: string) {
  return apiRequest<
    TriageAssessmentRecord & { patient_id: string; name: string; labels: Record<string, string> }
  >(`/care/assessments/${id}/`, { accessToken });
}

// ── Client record ──

export interface ClientBanner {
  patient_id: string;
  /** Set when opened by a merged temporary record's id — the page moves to `patient_id`. */
  opened_as?: string;
  name: string;
  preferred_name: string;
  identity_status: IdentityStatus;
  identity_label: string;
  identity_description: string;
  citramac_number: string;
  mrn: string;
  age: number | null;
  sex: string;
  date_of_birth: string | null;
  payer: string;
  phone: string;
  next_of_kin: string;
  referral_source: string;
  allergy: {
    state: "known" | "suspected" | "none" | "unknown";
    items: {
      substance: string;
      reaction: string;
      verification_status: string;
      suspected?: boolean;
    }[];
  };
  setting: {
    type: "INPATIENT" | "OUTPATIENT";
    /** The current admission, for links to its discharge; null for an outpatient. */
    admission_id?: string | null;
    ward: string | null;
    bed: string | null;
    status: string;
  };
  priority: PriorityOrBlank;
  alerts: { id: string; code: string; label: string }[];
  /** Responsible clinician: the admitting consultant, else the care coordinator,
   * else the registered doctor ("Unassigned" when none). */
  clinician: string;
  clinician_role: "Consultant" | "Care coordinator" | "Registered doctor" | "";
  /** The active care team as one line, else an admission's team name. */
  team: string;
  care_team: { name: string; role_label: string }[];
  /** Open (initiated / in-progress) tasks for this client. */
  open_tasks: number;
  /** BAN-10 / LGL-DATA-01 — legal admission status + notice countdown (master prompt §7A). */
  legal_status?: LegalBanner | null;
  episode_id: string | null;
  /** False once the client's latest episode has ended (its work is read as an episode record). */
  episode_open?: boolean;
  latest_triage_encounter_id: string | null;
  latest_signed_triage_encounter_id: string | null;
  journey_status?: Partial<Record<JourneyStageKey, JourneyStageStatus>>;
  psychiatry_encounter_id: string | null;
  /** Primary (else latest) active diagnosis; null for non-clinical staff. */
  diagnosis?: { code: string; description: string } | null;
  /** Open Priority Clinical Actions (tasks raised by triage). */
  priority_actions_open?: number;
}

/** An opaque fingerprint of the banner; polled to notice changes (not audited). */
export function getClientBannerVersion(accessToken: string, patientId: string) {
  return apiRequest<{ version: string }>(`/care/clients/${patientId}/banner/version/`, {
    accessToken,
  });
}

/** Care coordinator (EpisodeOfCare.careManager) and care team (CareTeam.participant). */
export interface CareTeamMember {
  id: string;
  user_id: string;
  name: string;
  role: string;
  role_label: string;
  assigned_at: string;
  assigned_by: string;
}

export interface ClientCareTeam {
  episode_id: string | null;
  coordinator: { id: string; name: string } | null;
  members: CareTeamMember[];
  roles: { code: string; display: string }[];
  can_set_coordinator: boolean;
  can_assign_team: boolean;
  current_user_id: string;
  staff: { id: string; name: string }[];
}

const careTeamPath = (patientId: string) => `/care/clients/${patientId}/care-team/`;

export function getClientCareTeam(accessToken: string, patientId: string) {
  return apiRequest<ClientCareTeam>(careTeamPath(patientId), { accessToken });
}

export function setCareCoordinator(accessToken: string, patientId: string, userId: string | null) {
  return apiRequest<ClientCareTeam>(careTeamPath(patientId), {
    method: "PUT",
    body: { coordinator: userId },
    accessToken,
  });
}

export function addCareTeamMember(
  accessToken: string,
  patientId: string,
  userId: string,
  role: string,
) {
  return apiRequest<ClientCareTeam>(careTeamPath(patientId), {
    method: "POST",
    body: { user: userId, role },
    accessToken,
  });
}

export function endCareTeamMember(accessToken: string, patientId: string, membershipId: string) {
  return apiRequest<ClientCareTeam>(careTeamPath(patientId), {
    method: "DELETE",
    body: { membership: membershipId },
    accessToken,
  });
}

export type JourneyStageKey =
  | "triage"
  | "priority-actions"
  | "intake"
  | "care-plan"
  | "interventions"
  | "outcomes"
  | "billing"
  | "follow-up";

/** One open Priority Clinical Action: a task raised by triage (meeting 2026-12-18). */
export interface PriorityAction {
  id: string;
  action_code: string;
  label: string;
  detail: string;
  status: "INITIATED" | "PENDING";
  priority: "" | "routine" | "urgent" | "asap";
  due_at: string | null;
  assignee: string;
  assignee_id: string | null;
  triage_encounter_id: string;
  /** The screen the work is done on. */
  link: string;
}

export function getPriorityActions(accessToken: string, patientId: string) {
  return apiRequest<{ results: PriorityAction[] }>(`/care/clients/${patientId}/priority-actions/`, {
    accessToken,
  });
}
export type JourneyStageStatus = "complete" | "in_progress" | "incomplete";

export function getClientBanner(accessToken: string, patientId: string, includeJourney = false) {
  const query = includeJourney ? "?journey=true" : "";
  return apiRequest<ClientBanner>(`/care/clients/${patientId}/banner/${query}`, { accessToken });
}

export interface VitalRow {
  id: string;
  recorded_at: string;
  systolic_bp: number | null;
  diastolic_bp: number | null;
  heart_rate: number | null;
  respiratory_rate: number | null;
  temperature_c: string | null;
  spo2: number | null;
  blood_glucose_mmol: string | null;
  consciousness?: string;
  supplemental_o2?: boolean | null;
  ews?: EwsResult;
  recorded_by: string;
}

export interface EwsResult {
  score: number;
  measured: number;
  total_parameters: number;
  complete: boolean;
  single_parameter_3: boolean;
  label: string;
  response: { tone: "ok" | "warn" | "bad"; text: string };
  approval: string;
  version: string;
}

export function getClientVitals(accessToken: string, patientId: string) {
  return apiRequest<{ results: VitalRow[] }>(`/care/clients/${patientId}/vitals/`, {
    accessToken,
  });
}

export interface TimelineEvent {
  at: string;
  kind: string;
  title: string;
  detail: string;
}

export function getClientTimeline(accessToken: string, patientId: string) {
  return apiRequest<{ results: TimelineEvent[] }>(`/care/clients/${patientId}/timeline/`, {
    accessToken,
  });
}

export interface OutcomeScore {
  id: string;
  instrument: string;
  score: number;
  items?: number[];
  flags?: string[];
  positive?: boolean | null;
  /** Supplementary answers (EPDS item 10, MDQ co-occurrence / impairment, PAWSS threshold). */
  detail?: Record<string, string | number>;
  context?: string;
  /** `assessment-timepoint` code. */
  timepoint?: string;
  note?: string;
  recorded_at: string;
  source_intake: string | null;
}

export interface CarePlanActivity {
  id: string;
  title: string;
  goal: string;
  module: string;
  status: "PLANNED" | "SCHEDULED" | "ACTIVE" | "COMPLETED";
  created_at: string;
}

export interface EpisodeSummary {
  id: string;
  status: string;
  status_label: string;
  period_start: string;
  period_end: string | null;
  care_manager: string;
  /** EpisodeOfCare.type — the organisation's programme (group session eligibility). */
  programme?: { code: string; display: string } | null;
  /** Minutes from waitlist to first active; null if not yet active. */
  waiting_minutes: number | null;
  still_waiting: boolean;
  history: {
    status: string;
    status_label: string;
    period_start: string;
    period_end: string | null;
    changed_by: string;
  }[];
}

export interface AlertRecord {
  id: string;
  code: string;
  label: string;
  status: "ACTIVE" | "RESOLVED";
  raised_at: string;
  raised_by: string;
  resolved_at: string | null;
  resolved_by: string;
  /** Raised at a branch this user can't see: who raised it is withheld. */
  raised_elsewhere: boolean;
}

export interface ClientSnapshot {
  presenting_concern: string;
  triage: TriageAssessmentRecord | null;
  diagnoses: { id: string; code: string; description: string; is_primary: boolean }[];
  latest_vitals: VitalRow | null;
  next_appointment: { scheduled_for: string; appointment_type: string } | null;
  care_plan_activities: CarePlanActivity[];
  latest_scores: Partial<Record<"PHQ9" | "GAD7", OutcomeScore>>;
  episode: EpisodeSummary | null;
  alerts: AlertRecord[];
}

export function getClientSnapshot(accessToken: string, patientId: string) {
  return apiRequest<ClientSnapshot>(`/care/clients/${patientId}/snapshot/`, { accessToken });
}

export type ConsentType =
  | "DATA_SHARING_HIE"
  | "AI_NOTE_PROCESSING"
  /** Facility wording for appointment messages (a template type, not a decision). */
  | "APPOINTMENT_MESSAGES"
  /** The client's decision per channel, recorded against APPOINTMENT_MESSAGES wording. */
  | "APPOINTMENT_SMS"
  | "APPOINTMENT_EMAIL"
  /** Facility wording for a consent document (documents catalogue CON-01..11). */
  | `DOC-CON-${string}`;

/** One message sent to a client about an appointment (appointment_messages.status). */
export interface AppointmentMessage {
  kind: "BOOKED" | "RESCHEDULED" | "REMINDER";
  label: string;
  channel: "SMS" | "EMAIL";
  status: "PENDING" | "SENT" | "FAILED" | "NOT_CONFIGURED";
  at: string;
}

export interface AppointmentChannelConsent {
  decision: "YES" | "NO" | "NOT_ASKED" | string;
  captured_at: string | null;
  captured_by: string;
  consent_text_version: string;
}

export interface ConsentTemplate {
  id: string;
  consent_type: ConsentType;
  version: string;
  text: string;
  active: boolean;
  created_at: string;
  created_by: string;
}

export interface ClientLegal {
  active_consent_template: ConsentTemplate | null;
  current_consent: { granted: boolean; captured_at: string | null };
  /** AI-assisted psychotherapy note processing — offered only where the
   * organisation has turned the AI assistance on. */
  ai_consent: {
    offered: boolean;
    template: ConsentTemplate | null;
    decision: "YES" | "NO" | "NOT_ASKED" | string;
    captured_at: string | null;
    captured_by: string;
    consent_text_version: string;
  };
  /** Agreement to SMS / email about the client's appointments, per channel. */
  appointment_messages: {
    template: ConsentTemplate | null;
    sms: AppointmentChannelConsent;
    email: AppointmentChannelConsent;
    contact_phone: string;
    contact_email: string;
  };
  data_sharing_consent: {
    id: string;
    consent_type: string;
    granted: boolean;
    consent_text_version: string;
    captured_at: string;
    captured_by: string;
  }[];
  admissions: {
    id: string;
    admitted_at: string;
    status: string;
    admission_type: "VOLUNTARY" | "INVOLUNTARY";
    admission_type_label: string;
    /** The legal basis is the client's legal admission status, not these legacy fields. */
    legal_status_linked: boolean;
    consent_status: string;
    capacity_assessed: boolean | null;
    consent_at: string | null;
    legal_status: string;
    legal_order_reference: string;
    legal_order_date: string | null;
    legal_review_due_date: string | null;
    authorizing_professional: string;
    next_of_kin_notification: string;
    next_of_kin_notification_code: string;
    consent_status_code: "" | "PENDING" | "OBTAINED" | "DECLINED";
    consent_notes: string;
    legal_rationale: string;
    oversight_notes: string;
    next_of_kin_notes: string;
  }[];
}

export function recordDataSharingConsent(
  accessToken: string,
  patientId: string,
  granted: boolean,
  consentType: ConsentType = "DATA_SHARING_HIE",
) {
  return apiRequest<{
    id: string;
    granted: boolean;
    consent_text_version: string;
    captured_at: string;
  }>(`/care/clients/${patientId}/consent/`, {
    method: "POST",
    body: { granted, consent_type: consentType },
    accessToken,
  });
}

export function listConsentTemplates(accessToken: string) {
  return apiRequest<{
    results: ConsentTemplate[];
    /** Every wording a facility can set, consent documents included. */
    types: { type: ConsentType; label: string }[];
  }>("/care/consent-templates/", { accessToken });
}

export function createConsentTemplate(
  accessToken: string,
  payload: { version: string; text: string; consent_type?: ConsentType },
) {
  return apiRequest<ConsentTemplate>("/care/consent-templates/", {
    method: "POST",
    body: payload,
    accessToken,
  });
}

export function resolveAlert(accessToken: string, alertId: string) {
  return apiRequest<{ id: string; status: string }>(`/care/alerts/${alertId}/resolve/`, {
    method: "POST",
    accessToken,
  });
}

export interface TriageThresholds {
  rules_version: string;
  vital_thresholds: {
    systolic_above: number;
    pulse_above: number;
    pulse_below: number;
    spo2_below: number;
    temperature_above: number;
  };
  recheck_interval_minutes: Record<Priority, number>;
  triage_target_minutes: number;
}

export function getTriageThresholds(accessToken: string) {
  return apiRequest<TriageThresholds>("/care/triage/thresholds/", { accessToken });
}

export function getClientLegal(accessToken: string, patientId: string) {
  return apiRequest<ClientLegal>(`/care/clients/${patientId}/legal/`, { accessToken });
}

export interface IntakeAssessment {
  id: string;
  patient: string;
  episode: string | null;
  encounter: string | null;
  presenting_concern: string;
  history: string;
  symptoms: string[];
  risk_level: "" | "LOW" | "MODERATE" | "HIGH";
  risk_notes: string;
  mse_appearance: string;
  mse_behaviour: string;
  mse_mood: string;
  mse_affect: string;
  gad7_score: number | null;
  phq9_score: number | null;
  formulation: string;
  clinical_decision: string;
  care_needs: string[];
  author_name: string;
  created_at: string;
  version: number;
  status: "DRAFT" | "SIGNED";
  completeness: "" | "COMPLETE" | "PARTIAL" | "UNABLE";
  signed_at: string | null;
  sections?: IntakeSections;
}

export type IntakePayload = Omit<
  IntakeAssessment,
  | "id"
  | "patient"
  | "episode"
  | "encounter"
  | "author_name"
  | "created_at"
  | "version"
  | "status"
  | "completeness"
  | "signed_at"
>;

export function listIntakeAssessments(accessToken: string, patientId: string) {
  return apiRequest<{ results: IntakeAssessment[] }>(`/care/clients/${patientId}/intake/`, {
    accessToken,
  });
}

export interface OutcomeSummary {
  instrument: string;
  name: string;
  max: number;
  approval: "approved" | "illustrative";
  baseline: { score: number; at: string };
  latest: { score: number; band: string; at: string; flags: string[] };
  series: { score: number; at: string }[];
  change: {
    text: string;
    direction: "flat" | "good" | "bad";
    reliable: boolean;
    clinically_significant: boolean;
  };
}

export interface InstrumentDef {
  code: string;
  name: string;
  title: string;
  kind: "items" | "total";
  max: number;
  items: { text: string; options: { points: number; label: string }[] }[];
  bands: { upTo: number; label: string }[];
  higherIsWorse: boolean;
  approval: "approved" | "illustrative";
  experimental: boolean;
  hasPositiveFlag: boolean;
  /** Positive / negative is derived on the server from the published rule (MDQ). */
  positiveRule?: boolean;
  /** Questions answered alongside the items or total; each is required. */
  supplementary?: {
    key: string;
    text: string;
    options: { value: string | number; label: string }[];
  }[];
  /** A supplementary answer that ends the screen before the items (PAWSS threshold 'No'). */
  gate?: { key: string; value: string | number } | null;
  withdrawal?: boolean;
}

export interface ToolRow {
  key: string;
  name: string;
  kind: "link" | "score";
  status:
    "Recommended" | "In progress" | "Completed" | "Declined" | "Not approved" | "Not indicated";
  why: string[];
  later: boolean;
  /** Why a "Not approved" tool cannot be started. */
  note: string;
  decision: { status: string; reason: string; at: string; by: string } | null;
  last: { score: number; band: string; at: string } | null;
}

export function getInstruments(accessToken: string) {
  return apiRequest<{ results: InstrumentDef[]; ews: { version: string; approval: string } }>(
    "/care/instruments/",
    { accessToken },
  );
}

export function getClientTools(accessToken: string, patientId: string) {
  return apiRequest<{ results: ToolRow[] }>(`/care/clients/${patientId}/tools/`, { accessToken });
}

export function decideTool(
  accessToken: string,
  patientId: string,
  tool: string,
  status: "ACCEPTED" | "DECLINED" | "RECONSIDERED",
  reason = "",
) {
  return apiRequest<{ results: ToolRow[] }>(`/care/clients/${patientId}/tools/${tool}/decision/`, {
    method: "POST",
    body: { status, reason },
    accessToken,
  });
}

export function recordAssessment(
  accessToken: string,
  patientId: string,
  payload: {
    instrument: string;
    answers?: number[];
    total?: number;
    positive?: boolean;
    context?: string;
    note?: string;
    detail?: Record<string, string | number>;
    timepoint?: string;
    /** When the assessment was done, if earlier than now (ISO date-time). */
    assessed_at?: string;
  },
) {
  return apiRequest<OutcomeScore>(`/care/clients/${patientId}/assessments/`, {
    method: "POST",
    body: payload,
    accessToken,
  });
}

export interface WithdrawalScale {
  instrument: string;
  name: string;
  protocolConfigured: boolean;
  latest: { score: number; band: string; at: string } | null;
  flags: string[];
  nextDueAt: string | null;
  overdue: boolean;
  lastAttempt: { reason: string; at: string } | null;
  /** Facility protocol thresholds (settings.WITHDRAWAL_PROTOCOL) — null when unset. */
  prnThreshold: number | null;
  severeThreshold: number | null;
  /** Scored totals, oldest first, for the serial chart. */
  series: { score: number; at: string }[];
  /** Latest scores and unable-to-score attempts, newest first. */
  history: { at: string; score: number | null; band: string; unable: string; by: string }[];
}

export function getWithdrawal(accessToken: string, patientId: string) {
  return apiRequest<{
    scales: WithdrawalScale[];
    recommended: string | null;
    substance: string;
    /** Intake's main substance is benzodiazepines (only an approved scale is suggested). */
    benzodiazepine: boolean;
    /** The care plan's "Detox / withdrawal management" action. */
    management: "open" | "completed" | "none";
  }>(`/care/clients/${patientId}/withdrawal/`, { accessToken });
}

/** Withdrawal management finished: completes the care-plan action (and its tasks). */
export function completeWithdrawalManagement(accessToken: string, patientId: string, note = "") {
  return apiRequest<{ id: string }>(`/care/clients/${patientId}/withdrawal/complete/`, {
    method: "POST",
    body: { note },
    accessToken,
  });
}

export function recordUnableToScore(
  accessToken: string,
  patientId: string,
  instrument: string,
  reason: string,
) {
  return apiRequest<{ id: string }>(`/care/clients/${patientId}/withdrawal/`, {
    method: "POST",
    body: { instrument, reason },
    accessToken,
  });
}

export function getOutcomeScores(accessToken: string, patientId: string) {
  return apiRequest<{ results: OutcomeScore[]; summary: OutcomeSummary[] }>(
    `/care/clients/${patientId}/outcomes/`,
    {
      accessToken,
    },
  );
}

export interface CarePlan {
  id: string;
  patient: string;
  episode: string;
  plan_type: string;
  interventions: string[];
  goals: string;
  review_date: string | null;
  care_coordinator: string | null;
  care_coordinator_name: string;
  activities: CarePlanActivity[];
  updated_at: string;
  recommendation: string;
  suggestions: { title: string; goal: string; module: string }[];
}

export interface InterventionCorrection {
  at: string;
  by: string;
  reason: string;
  before: Record<string, unknown>;
  after: Record<string, unknown>;
}

export interface InterventionRecord {
  id: string;
  activity: string | null;
  module: string;
  activity_title: string;
  activity_goal: string;
  performed_at: string;
  provider: string | null;
  provider_name: string;
  intervention: string;
  note: string;
  response: string;
  outcome: string;
  next_action: string;
  completes_activity: boolean;
  billable: boolean;
  billing_service: string | null;
  billing_service_name: string | null;
  quantity: number;
  voided_at: string | null;
  void_reason: string;
  corrections: InterventionCorrection[];
  /** A signed medical review's codes (served `medical-review-*` value sets). */
  medical_review: {
    reason: string;
    physical_cause: string;
    impression: string;
    outcome: string;
    re_review_at: string | null;
  } | null;
}

export function listInterventions(accessToken: string, patientId: string) {
  return apiRequest<{ results: InterventionRecord[] }>(
    `/care/clients/${patientId}/interventions/`,
    { accessToken },
  );
}

/** A delivery recorded from an Interventions module. Billing follows the
 * module's tariff line server-side — the client never picks a service. */
export function recordIntervention(
  accessToken: string,
  patientId: string,
  payload: {
    module: string;
    activity: string | null;
    intervention: string;
    note: string;
    quantity: number;
    response?: string;
    outcome?: string;
    next_action?: string;
    completes_activity?: boolean;
  },
) {
  return apiRequest<InterventionRecord>(`/care/clients/${patientId}/interventions/`, {
    method: "POST",
    body: payload,
    accessToken,
  });
}

/** Correct a delivery recorded in error: it stays on record, marked corrected,
 * and leaves billing and delivered totals. */
export function voidIntervention(accessToken: string, id: string, reason: string) {
  return apiRequest<InterventionRecord>(`/care/interventions/${id}/void/`, {
    method: "POST",
    body: { reason },
    accessToken,
  });
}

export type InterventionGroup = "Assess" | "Treat" | "Support" | "Close-out";

/** A note a clinician logged while confirming a care-plan action. */
export interface CarePlanNote {
  id: string;
  text: string;
  author: string;
  at: string;
}

export interface InterventionAction {
  id: string;
  /** Catalogue key ("" for an action documented on the earlier care-plan screen). */
  key?: string;
  title: string;
  goal: string;
  modules: string[];
  status: CarePlanActivity["status"];
  status_display: string;
  priority: PriorityOrBlank;
  instructions: string;
  /** Accepted / Modified / Added by clinician, with the first recommendation reason. */
  decision_display: string;
  why: string;
  due_at: string | null;
  /** Past due, not completed, and not Routine (v4). */
  overdue: boolean;
  /** The live care-plan goals this action works towards. */
  goals?: string[];
  /** Who is responsible for delivering it ("" when no one is named). */
  responsible?: string;
  responsible_id?: string;
  /** Served `care-plan-frequency` code, or "". */
  frequency?: string;
  frequency_display?: string;
  planned_sessions?: number | null;
  records: number;
  /** How many of `records` are this client's group-session entries. */
  group_records?: number;
  latest_by: string;
  latest_at: string | null;
  /** Latest note logged when this action was confirmed, if one was written. */
  note: CarePlanNote | null;
}

export interface InterventionModule {
  code: string;
  name: string;
  group: InterventionGroup;
  options: string[];
  recommended: boolean;
  reason: string;
  action_id: string | null;
  /** Tariff line this module charges against; null when not separately priced. */
  billing_service: string | null;
  /** The facility has that tariff line set up, so a delivery creates a charge. */
  billable: boolean;
  /** Facility rate; null when none is configured — never assumed. */
  rate: string | null;
  /** Set when the module's own workflow raises the charge (e.g. "signing the discharge"). */
  charged_by: string;
  delivered: number;
  /** Modules whose records this card counts and lists (Psychotherapy includes group sessions). */
  history_modules: string[];
  unit: string;
  note: string;
  /** Care-plan actions this module delivers. */
  linked_actions: string[];
  /** The facility's configured SHA code for the tariff line — blank when not configured. */
  sha_code: string;
  /** A configured payer requires pre-authorisation for this service. */
  preauth: boolean;
}

export interface InterventionContext {
  client: string;
  diagnoses: string[];
  allergies: string;
  /** Signed intake risk formulation; blank when none is signed. */
  risk: string;
  risk_change_72h: string;
  alerts: string[];
  medicines: string[];
  goals: string[];
}

export interface InterventionWorkspace {
  /** False once the episode has ended: nothing is recommended any more. */
  episode_open: boolean;
  episode_ended_at: string | null;
  has_plan: boolean;
  /** The care plan has a signed version (v4 "confirmed"). */
  plan_signed: boolean;
  actions: InterventionAction[];
  scheduled_sessions: PsychiatryScheduledSession[];
  modules: InterventionModule[];
  context: InterventionContext;
}

/** What the record already holds for a medical review (read-only, nothing stored). */
export interface MedicalReviewSummary {
  /** The signed-in user is a prescriber, who may sign a medical review. */
  can_sign: boolean;
  /** This episode's diagnoses, primary first; none ruled out or entered in error. */
  diagnoses: {
    id: string;
    noted_at: string;
    primary: boolean;
    certainty: string;
    /** "" when the ICD-11 code is under review. */
    code: string;
    name: string;
    status: string;
  }[];
  /** Who a plan's task can be given to: clinical staff at the client's branch. */
  staff: { id: string; name: string; nurse: boolean }[];
  vitals: VitalRow | null;
  allergies: {
    substance: string;
    reaction: string;
    severity: string;
    type: string;
    verified: string;
  }[];
  /** Current orders only: active or on hold, course not ended. */
  medicines: {
    id: string;
    drug: string;
    dose: string;
    route: string;
    frequency: string;
    duration: string;
    status: "active" | "on-hold";
    prescribed_by: string;
    prescribed_at: string;
  }[];
  /** Validated results (those needing acknowledgement first) and tests still awaited. */
  labs: {
    results: {
      id: string;
      name: string;
      value: string;
      unit: string;
      reference_range: string;
      abnormal: boolean;
      critical: boolean;
      recorded_at: string;
      needs_acknowledging: boolean;
      correction_pending: boolean;
    }[];
    pending: { id: string; name: string; status: string; ordered_at: string }[];
  };
  reported_medicines: {
    name: string;
    dose: string;
    frequency: string;
    route: string;
    status: string;
  }[];
  intake: { signed_at: string | null; history: { label: string; value: string }[] };
}

export function getMedicalReviewSummary(accessToken: string, patientId: string) {
  return apiRequest<MedicalReviewSummary>(`/care/clients/${patientId}/medical-review/summary/`, {
    accessToken,
  });
}

export type ReviewActionKind =
  | "LAB_TESTS"
  | "REPEAT_VITALS"
  | "OBSERVATION_LEVEL"
  | "PSYCHIATRIC_REVIEW"
  | "NURSING_INSTRUCTION"
  | "OTHER";

/** What signing carries out; each kind sends only its own fields. */
export interface MedicalReviewPlanInput {
  actions: {
    kind: ReviewActionKind;
    codes?: string[];
    priority?: string;
    level?: string;
    reason?: string;
    urgent?: boolean;
    text?: string;
    assignee?: string;
    due_at?: string;
  }[];
  note: string;
  transfer: { destination: string; reason: string; urgency: string } | null;
}

/** How a signed review's plan stands now. */
export interface MedicalReviewPlanProgress {
  actions: {
    id: string;
    text: string;
    status: string;
    done: boolean;
    due_at: string | null;
    /** The open task this screen can mark done, or null. */
    task: string | null;
  }[];
  note: string;
}

export function getMedicalReviewPlan(accessToken: string, recordId: string) {
  return apiRequest<MedicalReviewPlanProgress>(`/care/medical-reviews/${recordId}/plan/`, {
    accessToken,
  });
}

export function completeCareTask(accessToken: string, id: string) {
  return apiRequest<CareTask>(`/care/tasks/${id}/`, {
    method: "PATCH",
    body: { status: "COMPLETED" },
    accessToken,
  });
}

/** Codes come from the served `medical-review-*` value sets. */
export interface MedicalReviewPayload {
  /** The same id on a retry records the review once. */
  client_request_id: string;
  reason: string;
  findings: string;
  physical_cause: string;
  impression: string;
  outcome: string;
  /** Facility date and time; required for "Treat and re-review". */
  re_review_at: string | null;
  plan: MedicalReviewPlanInput;
}

export function signMedicalReview(
  accessToken: string,
  patientId: string,
  payload: MedicalReviewPayload,
) {
  return apiRequest<InterventionRecord>(`/care/clients/${patientId}/medical-review/`, {
    method: "POST",
    body: payload,
    accessToken,
  });
}

export function getInterventionWorkspace(accessToken: string, patientId: string) {
  return apiRequest<InterventionWorkspace>(`/care/clients/${patientId}/interventions/workspace/`, {
    accessToken,
  });
}

// ── Billing ──

export type BillingStatus = "unbilled" | "claimed" | "paid" | "partial" | "partial-claim";

export interface BillingEvent {
  id: string;
  client_id: string;
  client_name: string;
  client_number: string;
  service: string;
  payer: string;
  delivered_at: string;
  quantity: number;
  amount: string;
  paid_amount: string;
  claimed_balance: string;
  unbilled_balance: string;
  status: BillingStatus;
}

export interface BillingOverview {
  summary: Record<"services" | "unbilled" | "claimed" | "paid", { amount: string; count: number }>;
  events: BillingEvent[];
  unpriced_services: string[];
  currency: string;
}

export function getBillingOverview(accessToken: string) {
  return apiRequest<BillingOverview>("/care/billing/", { accessToken });
}

export interface BillingServicePayerRate {
  /** "INSURER" for one of the organisation's insurers; else SHA / PRIVATE / EMPLOYER. */
  payer: string;
  /** The organisation's insurer (id) when payer is INSURER. */
  insurer?: string | null;
  insurer_name?: string;
  payer_code: string;
  rate: string | null;
  requires_preauth: boolean;
  active: boolean;
}

export interface BillingService {
  id: string;
  code: string;
  category: string;
  name: string;
  display_name: string;
  description: string;
  medicine_name: string;
  mass: string;
  is_medication: boolean;
  cost: string | null;
  markup_percent: string | null;
  tax_percent: string | null;
  rate: string | null;
  remarks: string;
  active: boolean;
  /** The platform catalogue entry this line was added from, if any. */
  catalogue_item: string | null;
  payer_rates: BillingServicePayerRate[];
}

export function listBillingServices(accessToken: string) {
  return apiRequest<BillingService[]>("/care/billing-services/", { accessToken });
}

export function updateBillingService(
  accessToken: string,
  id: string,
  payload: Partial<
    Pick<
      BillingService,
      | "code"
      | "category"
      | "description"
      | "medicine_name"
      | "mass"
      | "cost"
      | "markup_percent"
      | "tax_percent"
      | "rate"
      | "remarks"
      | "active"
    >
  > & { payer_rates?: BillingServicePayerRate[] },
) {
  return apiRequest<BillingService>(`/care/billing-services/${id}/`, {
    method: "PATCH",
    body: payload,
    accessToken,
  });
}

/** A tariff line the Org Admin writes (a service not in the catalogue). */
export function createBillingService(
  accessToken: string,
  payload: {
    name?: string;
    category: string;
    description?: string;
    medicine_name?: string;
    mass?: string;
    rate?: string | null;
  },
) {
  return apiRequest<BillingService>("/care/billing-services/", {
    method: "POST",
    body: payload,
    accessToken,
  });
}

/** One platform catalogue entry as the Org Admin sees it: no price, ever. */
export interface TariffCatalogueEntry {
  id: string;
  category: string;
  name: string;
  description: string;
  medicine_name: string;
  mass: string;
  /** Already a line on this organisation's tariff. */
  on_tariff: boolean;
}

export function listTariffCatalogue(accessToken: string) {
  return apiRequest<TariffCatalogueEntry[]>("/care/billing-services/catalogue/", { accessToken });
}

/** Adds the entries to the organisation's tariff, unpriced. Returns the lines added. */
export function addFromCatalogue(accessToken: string, items: string[]) {
  return apiRequest<BillingService[]>("/care/billing-services/catalogue/", {
    method: "POST",
    body: { items },
    accessToken,
  });
}

// ── The organisation's own insurers (guide.md 2026-11-26) ──

export interface Insurer {
  id: string;
  name: string;
  active: boolean;
}

export function listInsurers(accessToken: string, activeOnly = false) {
  return apiRequest<Insurer[]>(`/claims/insurers/${activeOnly ? "?active=1" : ""}`, {
    accessToken,
  });
}

export function createInsurer(accessToken: string, name: string) {
  return apiRequest<Insurer>("/claims/insurers/", {
    method: "POST",
    body: { name },
    accessToken,
  });
}

export function updateInsurer(
  accessToken: string,
  id: string,
  payload: Partial<Pick<Insurer, "name" | "active">>,
) {
  return apiRequest<Insurer>(`/claims/insurers/${id}/`, {
    method: "PATCH",
    body: payload,
    accessToken,
  });
}

// ── Super Admin → Service Catalogue (names only; organisations set prices) ──

export interface ServiceCatalogueItem {
  id: string;
  category: string;
  name: string;
  description: string;
  medicine_name: string;
  mass: string;
  active: boolean;
  updated_at: string;
}

export type ServiceCataloguePayload = Partial<
  Pick<
    ServiceCatalogueItem,
    "category" | "name" | "description" | "medicine_name" | "mass" | "active"
  >
>;

export function listServiceCatalogue(accessToken: string) {
  return apiRequest<ServiceCatalogueItem[]>("/platform/service-catalogue/", { accessToken });
}

export function createServiceCatalogueItem(accessToken: string, payload: ServiceCataloguePayload) {
  return apiRequest<ServiceCatalogueItem>("/platform/service-catalogue/", {
    method: "POST",
    body: payload,
    accessToken,
  });
}

export function updateServiceCatalogueItem(
  accessToken: string,
  id: string,
  payload: ServiceCataloguePayload,
) {
  return apiRequest<ServiceCatalogueItem>(`/platform/service-catalogue/${id}/`, {
    method: "PATCH",
    body: payload,
    accessToken,
  });
}

// ── Dashboard, outpatients, reports ──

export interface CareDashboard {
  total_clients: number;
  new_this_week: number;
  inpatients: number;
  beds_available: number;
  outpatients: number;
  outpatients_new_today: number;
  red_orange: number;
  triage_due: number;
  /** How many of the whole triage queue are overdue (not just the rows shown). */
  triage_overdue: number;
  psychiatry_queued: number;
  caseload_count: number;
  appointments_today: number;
  follow_ups_overdue: number;
  discharged_without_follow_up: number;
  group_session_count: number;
  group_follow_up_open: number;
  recent_activity: { at: string; title: string; detail: string }[];
  triage_arrivals: WorklistRow[];
  /** The signed-in clinician's own work (owner decision 2026-11-05). */
  mine?: {
    clients: number;
    /** Care-plan actions this clinician is responsible for (open episodes). */
    interventions?: { assigned: number; in_progress: number; completed: number };
    appointments_today: CareDashboard["todays_appointments"];
    red_orange: { patient_id: string; name: string; priority: "RED" | "ORANGE" }[];
  };
  todays_appointments: {
    id: string;
    patient_id: string;
    patient: string;
    scheduled_for: string;
    appointment_type: string;
    mode: string;
    status: string;
    status_label: string;
    provider: string;
    messages: AppointmentMessage[];
  }[];
  generated_at: string;
}

export function getCareDashboard(accessToken: string) {
  return apiRequest<CareDashboard>("/care/dashboard/", { accessToken });
}

export interface OutpatientRow {
  patient_id: string;
  name: string;
  citramac_number: string;
  diagnosis: string;
  priority: PriorityOrBlank;
  last_visit: string | null;
  next_appointment: string | null;
  status: string;
}

export interface CareReports {
  /** Clients with an open episode of care. */
  clients_in_care: number;
  awaiting_triage: number;
  rechecks_due: number;
  triages_signed_today: number;
  inpatients: number;
  occupied_beds: number;
  total_beds: number;
  appointments_today: number;
  priority_distribution: { priority: Priority; count: number }[];
}

export function getCareReports(accessToken: string) {
  return apiRequest<CareReports>("/care/reports/", { accessToken });
}

/** Clinical Report (counts only, one branch and period; nothing stored). */
export interface ClinicalReport extends NacadaSummary {
  branch_id: string;
  reference: string;
  generated_at: string;
  branches: { id: string; name: string }[];
}

export interface ClinicalReportQuery {
  branch?: string;
  period_start?: string;
  period_end?: string;
}

export function clinicalReportQuery(query: ClinicalReportQuery) {
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(query)) if (value) params.set(key, value);
  const text = params.toString();
  return text ? `?${text}` : "";
}

export function getClinicalReport(accessToken: string, query: ClinicalReportQuery = {}) {
  return apiRequest<ClinicalReport>(`/care/clinical-report/${clinicalReportQuery(query)}`, {
    accessToken,
  });
}

/** The print endpoint (Preview, or `&output=pdf`) for DocumentActions. */
export function clinicalReportPrintPath(query: ClinicalReportQuery) {
  return `/care/clinical-report/print/${clinicalReportQuery(query)}`;
}

// ── Sectioned intake (served schema → draft → sign) ──

export interface IntakeField {
  key: string;
  label: string;
  type:
    | "text"
    | "textarea"
    | "number"
    | "date"
    | "datetime"
    | "select"
    | "multi"
    | "check"
    /** One short note per answer chosen in `keyed_on` (e.g. per ticked symptom). */
    | "keyed_notes";
  keyed_on?: string;
  placeholder?: string;
  valueset?: string;
  unit?: string;
  min?: number;
  step?: number;
  /** Codes of a multi-choice answer that can't be ticked together. */
  exclusive?: string[][];
  max?: number;
  hint?: string;
  rows?: number;
  full?: boolean;
  required?: boolean;
  restricted?: boolean;
  group?: string;
  highlight?: string[];
  /** Shown (and kept) only while another field of the section holds one of these codes. */
  show_when?: { field: string; in: string[] };
}

export interface IntakeSectionSpec {
  key: string;
  n: string;
  title: string;
  core: boolean;
  required?: boolean;
  kind?: "risk" | "meds" | "allergy" | "mse" | "formulation" | "tools" | "close" | "substances";
  fields: IntakeField[];
  /** Per-substance card fields (Section 8). */
  cardFields?: IntakeField[];
}

export interface IntakeRiskRow {
  key: string;
  label: string;
  options: string[];
  none: string[];
  active: string[];
  single?: boolean;
}

export interface IntakeSchema {
  version: string;
  sections: IntakeSectionSpec[];
  required: string[];
  riskRows: IntakeRiskRow[];
  mseDomains: { key: string; label: string; valueset: string | null; required?: boolean }[];
  mseNormal: Record<string, string>;
  sectionStates: string[];
}

export type IntakeSectionState = "Not started" | "In progress" | "Complete" | "Not applicable";
export type IntakeSections = Record<string, Record<string, unknown>>;

export interface IntakeDraft {
  id: string;
  /** False for a draft just cloned from the signed version and not yet changed. */
  edited?: boolean;
  /** Version 2+: why the signed intake is being edited. */
  edit_reason?: string;
  version: number;
  status: "DRAFT" | "SIGNED";
  completeness: "" | "COMPLETE" | "PARTIAL" | "UNABLE";
  sections: IntakeSections;
  section_state: Record<string, IntakeSectionState>;
  section_overview: Record<string, IntakeSectionState>;
  current_section: string;
  outstanding_now: string[];
  outstanding: string[];
  risk_action_tasks: {
    id: string;
    action_code: string;
    action_label: string;
    action_detail: string;
    owner: string;
    status: CareTask["status"];
    assignee: string | null;
  }[];
  signed_at: string | null;
  created_at: string;
  author_name: string;
}

/** A signed intake as titled sections of label / answer (restricted fields withheld). */
export interface IntakeSummary {
  id: string;
  version: number;
  status: string;
  completeness: string;
  signed_on: string;
  signed_by: string;
  presenting_concern: string;
  risk_level: string;
  risk_notes: string;
  formulation: string;
  clinical_decision: string;
  gad7_score: number | null;
  phq9_score: number | null;
  outstanding: string[];
  /** Version 2+: why the signed intake was edited. */
  edit_reason: string;
  author: string;
  sections: { title: string; rows: { label: string; value: string }[] }[];
}

/** Why the signed intake is being edited — stored on the next version (the draft). */
export function setIntakeEditReason(accessToken: string, patientId: string, reason: string) {
  return apiRequest<IntakeDraft>(`/care/clients/${patientId}/intake/edit-reason/`, {
    method: "POST",
    body: { reason },
    accessToken,
  });
}

export function listIntakeSummaries(accessToken: string, patientId: string) {
  return apiRequest<{ results: IntakeSummary[] }>(`/care/clients/${patientId}/intake/summaries/`, {
    accessToken,
  });
}

export function getIntakeSchema(accessToken: string) {
  return apiRequest<IntakeSchema>("/care/intake/schema/", { accessToken });
}

export function openIntakeDraft(accessToken: string, patientId: string) {
  return apiRequest<IntakeDraft>(`/care/clients/${patientId}/intake/draft/`, { accessToken });
}

export function saveIntakeDraft(
  accessToken: string,
  patientId: string,
  payload: {
    sections?: IntakeSections;
    section_state?: Record<string, IntakeSectionState>;
    current_section?: string;
  },
) {
  return apiRequest<IntakeDraft>(`/care/clients/${patientId}/intake/draft/`, {
    method: "PUT",
    body: payload,
    accessToken,
  });
}

export function signIntake(
  accessToken: string,
  patientId: string,
  completeness: "COMPLETE" | "PARTIAL" | "UNABLE",
  taskAssignees: Record<string, string> = {},
) {
  return apiRequest<IntakeDraft>(`/care/clients/${patientId}/intake/sign/`, {
    method: "POST",
    body: { completeness, task_assignees: taskAssignees },
    accessToken,
  });
}

export interface MedicationHistoryRow {
  id: string;
  name: string;
  drug_code: string;
  dose: string;
  frequency: string;
  route: string;
  status: "TAKING" | "STOPPED" | "INTERMITTENT" | "UNKNOWN";
  reason: string;
  source: string;
  started_on: string | null;
  recorded_at: string;
}

export function listMedicationHistory(accessToken: string, patientId: string) {
  return apiRequest<{ results: MedicationHistoryRow[] }>(
    `/care/clients/${patientId}/medication-history/`,
    { accessToken },
  );
}

export function addMedicationHistory(
  accessToken: string,
  patientId: string,
  payload: Partial<Omit<MedicationHistoryRow, "id" | "recorded_at">> & { name: string },
) {
  return apiRequest<MedicationHistoryRow>(`/care/clients/${patientId}/medication-history/`, {
    method: "POST",
    body: payload,
    accessToken,
  });
}

export function updateMedicationHistory(
  accessToken: string,
  entryId: string,
  payload: Partial<Omit<MedicationHistoryRow, "id" | "recorded_at">> & { name: string },
) {
  return apiRequest<MedicationHistoryRow>(`/care/medication-history/${entryId}/`, {
    method: "PUT",
    body: payload,
    accessToken,
  });
}

export function retireMedicationHistory(accessToken: string, entryId: string) {
  return apiRequest<void>(`/care/medication-history/${entryId}/`, {
    method: "DELETE",
    accessToken,
  });
}

export type AllergyType = "ALLERGY" | "INTOLERANCE" | "ADR";

export interface IntakeAllergyRecord {
  id: string;
  substance: string;
  /** Kenya Core ingredient code (`active-components-cs`); "" when not yet coded. */
  substance_code: string;
  substance_code_display: string;
  reaction: string;
  /** `allergy-type` code — only ALLERGY hard-stops prescribing (INT-06). */
  allergy_type: AllergyType;
  /** `allergy-severity` code (older rows may hold free text). */
  severity: string;
  /** `allergy-criticality` code (HL7 low | high | unable-to-assess); "" when not yet set. */
  criticality: string;
  clinical_status: "ACTIVE" | "RESOLVED";
  verification_status: "UNCONFIRMED" | "CONFIRMED" | "REFUTED";
  source: string;
  /** Entered by a clinician as unconfirmed: under review, warns at prescribing. */
  suspected: boolean;
  /** A suspected allergy's open review; `can_review` is true only for its assignee. */
  review: { reviewer: string; referred: boolean; referral: string; can_review: boolean } | null;
  noted_at: string;
  recorded_by: string;
}

export interface IntakeAllergy {
  status: "NONE" | "ACTIVE_ALLERGIES" | "SUSPECTED" | "UNKNOWN";
  /** `allergy-info-source` code for the record as a whole. */
  info_source: string;
  confirmed_at: string | null;
  confirmed_by: string;
  records: IntakeAllergyRecord[];
}

export function getIntakeAllergy(accessToken: string, patientId: string) {
  return apiRequest<IntakeAllergy>(`/care/clients/${patientId}/allergy/`, { accessToken });
}

/** Status, source of information, or `confirm: true` ("Confirm — unchanged"). */
export function updateIntakeAllergy(
  accessToken: string,
  patientId: string,
  body: { status?: IntakeAllergy["status"]; info_source?: string; confirm?: boolean },
) {
  return apiRequest<IntakeAllergy>(`/care/clients/${patientId}/allergy/`, {
    method: "PUT",
    body,
    accessToken,
  });
}

export function addIntakeAllergy(
  accessToken: string,
  patientId: string,
  body: {
    substance: string;
    substance_code?: string;
    reaction?: string;
    allergy_type: AllergyType;
    severity?: string;
    /** Required: the clinician's judgement of the risk of a future serious reaction. */
    criticality: string;
    /** A suspected allergy: recorded unconfirmed and its review assigned to `reviewer`. */
    suspected?: boolean;
    reviewer?: string;
    review_note?: string;
    /** Reported at triage by someone other than the client: kept unconfirmed. */
    unconfirmed?: boolean;
  },
) {
  return apiRequest<IntakeAllergy>(`/care/clients/${patientId}/allergy/`, {
    method: "POST",
    body,
    accessToken,
  });
}

/** Edit a reaction, or resolve / refute it — records are never deleted. */
export function updateAllergyRecord(
  accessToken: string,
  recordId: string,
  body: Partial<
    Pick<
      IntakeAllergyRecord,
      "substance" | "substance_code" | "reaction" | "allergy_type" | "severity" | "criticality"
    >
  > & {
    status?: "ACTIVE" | "RESOLVED" | "REFUTED";
  },
) {
  return apiRequest<IntakeAllergy>(`/care/allergies/${recordId}/verify/`, {
    method: "PATCH",
    body,
    accessToken,
  });
}

/** Clinicians at the client's branch who can be given a suspected-allergy review. */
export function getAllergyReviewers(accessToken: string, patientId: string) {
  return apiRequest<{ people: { id: string; name: string }[] }>(
    `/care/clients/${patientId}/allergy/reviewers/`,
    { accessToken },
  );
}

/** The reviewer isn't sure and refers the client on; the allergy stays suspected. */
export function referAllergy(
  accessToken: string,
  recordId: string,
  body: { referred_to?: string; reason?: string },
) {
  return apiRequest<IntakeAllergy>(`/care/allergies/${recordId}/refer/`, {
    method: "POST",
    body,
    accessToken,
  });
}

export function verifyAllergy(
  accessToken: string,
  recordId: string,
  verdict: "CONFIRMED" | "REFUTED",
) {
  return apiRequest<IntakeAllergy>(`/care/allergies/${recordId}/verify/`, {
    method: "POST",
    body: { verification_status: verdict },
    accessToken,
  });
}

// ── Care plan workspace (decisions · with the client · tasks & reviews) ──

export type PlanPriority = "RED" | "ORANGE" | "YELLOW" | "GREEN";
export type PlanDecision = "ACCEPTED" | "MODIFIED" | "ADDED" | "DECLINED";

export interface PlanTask {
  id: string;
  label: string;
  owner_role: string;
  /** Named person, when the action was started at triage. */
  assignee?: string;
  due_at: string | null;
  done_at: string | null;
  done_by: string;
}

/** A Section N task this care-plan action carries out (triage_care_plan.py). */
export interface PlanTriageTask {
  id: string;
  label: string;
  assignee: string;
  status: "INITIATED" | "PENDING" | "COMPLETED";
  completed_at: string | null;
}

export interface PlanAction {
  id: string;
  key: string;
  name: string;
  decision: PlanDecision | "";
  priority: PlanPriority | "";
  recommended_priority: PlanPriority | "";
  instructions: string;
  reason: string;
  why: string[];
  status: string;
  due_at: string | null;
  bulk_accepted: boolean;
  note: CarePlanNote | null;
  tasks: PlanTask[];
  triage_tasks?: PlanTriageTask[];
  /** Delivery (care_plan_delivery): the goals it serves and who delivers it. */
  goal_ids: string[];
  responsible: StaffOption | null;
  participants: StaffOption[];
  /** Served `care-plan-frequency` code, or "". */
  frequency: string;
  planned_sessions: number | null;
  /** Who may be responsible, in words ("a prescriber"). */
  scope: string;
  can_reassign: boolean;
  /** True once the action is signed: reassigning then needs a reason. */
  reassign_needs_reason: boolean;
  /** Staff whose role covers this action ([] when you can't reassign it). */
  eligible: StaffOption[];
}

export interface StaffOption {
  id: string;
  name: string;
}

/** A treatment goal on the care plan (FHIR Goal). Signed goals are never
 * edited: they are ended with a coded outcome and a new goal is added. */
export interface CarePlanGoalRow {
  id: string;
  /** Served `care-plan-goal-category` code. */
  category: string;
  description: string;
  expected_outcome: string;
  target_date: string | null;
  signed: boolean;
  signed_in_version: number | null;
  created_by: string;
  created_at: string;
  ended_at: string | null;
  ended_by: string;
  /** Served `care-plan-goal-outcome` code once ended. */
  outcome: string;
  end_reason: string;
  action_keys: string[];
  /** Newest first; the first entry is the goal's current progress. */
  progress: GoalProgressEntry[];
}

export interface GoalProgressEntry {
  id: string;
  /** Served `care-plan-goal-progress` code. */
  status: string;
  note: string;
  recorded_by: string;
  recorded_at: string;
}

export interface CarePlanReviewRow {
  id: string;
  plan_version: number;
  /** Served `care-plan-review-decision` code. */
  decision: string;
  summary: string;
  next_review_date: string | null;
  reviewed_by: string;
  reviewed_at: string;
}

/** A goal in the client's own words (FHIR Goal), linked to an action and a 5P heading. */
export interface PlanGoal {
  goal: string;
  action_key: string;
  formulation: string;
  owner: string;
  review_date: string;
  source: string;
}

export interface CarriedScore {
  instrument: string;
  name: string;
  score: number;
  max: number;
  band: string;
  at: string;
  timepoint: string;
  approval: "approved" | "illustrative";
}

export interface PlanWorkspace {
  /** False once the plan's episode has ended: the plan is then read-only. */
  episode_open: boolean;
  episode_ended_at: string | null;
  version: number;
  confirmed_at: string | null;
  confirmed_by: string;
  rules_version: string;
  rules_approval: string;
  suggested_priority: PlanPriority;
  recommendations: {
    key: string;
    name: string;
    priority: PlanPriority;
    why: string[];
    decided: boolean;
  }[];
  actions: PlanAction[];
  goals: CarePlanGoalRow[];
  staff: StaffOption[];
  /** When the plan is next reviewed (YYYY-MM-DD); required to sign. */
  review_date: string | null;
  reviews: CarePlanReviewRow[];
  /** The latest signed psychiatric assessment's formulation, else the plan's own text. */
  formulation: {
    source: "psychiatric_assessment" | "plan";
    text: string;
    author: string;
    at: string | null;
  };
  primary_clinician: StaffOption | null;
  /** Prescribers at the branch who can be the primary clinician. */
  primary_candidates: StaffOption[];
  details: {
    rationale: string;
    senior_reviewer: string;
    contact_72h_at: string | null;
    means_counselling_done: boolean;
    goal_items: PlanGoal[];
    crisis_plan: string;
    family_involvement: string;
    advance_statement: string;
    naloxone_teaching: boolean;
    oat_offer: string;
  };
  other_actions: { key: string; name: string }[];
  carried_scores: CarriedScore[];
  intake: {
    state: "complete" | "partial" | "unsigned" | "none";
    reason_incomplete: string;
    what_matters: string;
    goals: string;
  };
  is_opioid: boolean;
  /** The client's current family-involvement consent decision (ConsentRecord). */
  family_consent: "NOT_ASKED" | "YES" | "NO" | "RESTRICTED";
  outstanding: string[];
  conflicts: string[];
  needs_safety_plan: boolean;
  priority_meaning: Record<PlanPriority, string>;
}

export function getPlanWorkspace(accessToken: string, patientId: string) {
  return apiRequest<PlanWorkspace>(`/care/clients/${patientId}/care-plan/workspace/`, {
    accessToken,
  });
}

export function decidePlanAction(
  accessToken: string,
  patientId: string,
  key: string,
  body: {
    decision: PlanDecision;
    priority?: PlanPriority;
    instructions?: string;
    reason?: string;
    /** Optional note saved to the record and shown beside the action in Interventions. */
    note?: string;
  },
) {
  return apiRequest<PlanWorkspace>(`/care/clients/${patientId}/care-plan/actions/${key}/decide/`, {
    method: "POST",
    body,
    accessToken,
  });
}

export interface PlanCatalogueItem {
  key: string;
  name: string;
  low: boolean;
  roles: string[];
  tasks: string[];
}

/** Every care plan the facility can offer, whether or not it is on this client's plan. */
export function getCarePlanCatalogue(accessToken: string) {
  return apiRequest<{ results: PlanCatalogueItem[] }>("/care/care-plan/catalogue/", {
    accessToken,
  });
}

export function updatePlanDetails(
  accessToken: string,
  patientId: string,
  body: Partial<Omit<PlanWorkspace["details"], "contact_72h_at">> & {
    contact_72h_at?: string | null;
  },
) {
  return apiRequest<PlanWorkspace>(`/care/clients/${patientId}/care-plan/details/`, {
    method: "PATCH",
    body,
    accessToken,
  });
}

export function listSeniors(accessToken: string) {
  return apiRequest<{ results: { id: string; name: string }[] }>("/care/seniors/", { accessToken });
}

export interface SafetyPlanDoc {
  id: string;
  version: number;
  signed_at: string | null;
  signed_by: string;
  copy_given_at: string | null;
  /** The client's and the witness's signatures on this version. */
  signatures: PartySignatureRow[];
  warning_signs: string;
  coping: string;
  self_talk: string;
  places_people_distract: string;
  people_to_ask: string;
  professionals: string;
  safer_surroundings: string;
  reasons_for_living: string;
  keepsake: string;
  language: "en" | "sw";
  /** Unable to establish a plan with the client yet (meeting 2026-12-18). */
  deferred_at?: string | null;
  deferred_by?: string;
  deferred_reason?: string;
  revisit_by?: string | null;
}

/** The latest safety plan, read only — creates nothing (null when there is none). */
export function peekSafetyPlan(accessToken: string, patientId: string) {
  return apiRequest<SafetyPlanDoc | null>(`/care/clients/${patientId}/safety-plan/?peek=1`, {
    accessToken,
  });
}

/** Opens the editable plan: the draft, else a new revision of the signed one, else v1. */
export function openSafetyPlan(accessToken: string, patientId: string) {
  return apiRequest<SafetyPlanDoc>(`/care/clients/${patientId}/safety-plan/`, { accessToken });
}

export function saveSafetyPlan(
  accessToken: string,
  patientId: string,
  body: Partial<SafetyPlanDoc>,
) {
  return apiRequest<SafetyPlanDoc>(`/care/clients/${patientId}/safety-plan/`, {
    method: "PUT",
    body,
    accessToken,
  });
}

/** The clinician signs the version; the client signs with them (or why they
 * cannot), and the clinician signs as witness. */
export function signSafetyPlan(
  accessToken: string,
  patientId: string,
  signatures: { client: SignatureInput; witness: SignatureInput },
) {
  return apiRequest<SafetyPlanDoc>(`/care/clients/${patientId}/safety-plan/sign/`, {
    method: "POST",
    body: { signatures },
    accessToken,
  });
}

/** "Unable to establish a safety plan with the client": why, and when it is revisited. */
export function deferSafetyPlan(
  accessToken: string,
  patientId: string,
  body: { reason: string; revisit_by: string },
) {
  return apiRequest<SafetyPlanDoc>(`/care/clients/${patientId}/safety-plan/defer/`, {
    method: "POST",
    body,
    accessToken,
  });
}

export function giveSafetyPlanCopy(accessToken: string, patientId: string) {
  return apiRequest<SafetyPlanDoc>(`/care/clients/${patientId}/safety-plan/copy/`, {
    method: "POST",
    accessToken,
  });
}

export interface MdtReviewRow {
  id: string;
  scheduled_for: string;
  held_at: string | null;
  attendees: string;
  notes: string;
  outcome: string;
  dissent: string;
  next_review: string | null;
}

export interface CosignRow {
  id: string;
  patient_id: string;
  patient_name: string;
  kind: string;
  what: string;
  status:
    "REQUESTED" | "SIGNED" | "DECLINED" | "ACKNOWLEDGED" | "INITIATED" | "PENDING" | "COMPLETED";
  requested_by: string;
  requested_at: string;
  decided_by: string;
  decided_at: string | null;
  decline_reason: string;
  thread: { by: string; at: string; note: string }[];
  inbox_kind: "" | "cosign" | "returned" | "discuss" | "psychiatric_review";
  sbar?: string;
  priority?: string;
  assignee?: string | null;
  outcome?: string;
  outcome_label?: string;
  outcome_note?: string;
}

export function listCosign(accessToken: string, patientId: string) {
  return apiRequest<{ results: CosignRow[] }>(`/care/clients/${patientId}/cosign/`, {
    accessToken,
  });
}

export function decideCosign(
  accessToken: string,
  id: string,
  action: "SIGN" | "DECLINE" | "DISCUSS",
  note = "",
) {
  return apiRequest<CosignRow>(`/care/cosign/${id}/decide/`, {
    method: "POST",
    body: { action, note },
    accessToken,
  });
}

export function acknowledgeCosign(accessToken: string, id: string) {
  return apiRequest<CosignRow>(`/care/cosign/${id}/acknowledge/`, { method: "POST", accessToken });
}

export function getDecisionInbox(accessToken: string) {
  return apiRequest<{ results: CosignRow[] }>("/care/decisions/", { accessToken });
}

export function startPsychiatricReviewRequest(accessToken: string, id: string) {
  return apiRequest<CosignRow>(`/care/psychiatric-review-requests/${id}/start/`, {
    method: "POST",
    accessToken,
  });
}

export function completePsychiatricReviewRequest(
  accessToken: string,
  id: string,
  outcome: string,
  outcomeNote = "",
) {
  return apiRequest<CosignRow>(`/care/psychiatric-review-requests/${id}/complete/`, {
    method: "POST",
    body: { outcome, outcome_note: outcomeNote },
    accessToken,
  });
}

// ── Intervention modules ──

export interface ObservationConfig {
  levels: { code: string; display: string; interval_minutes: number }[];
  locations: string[];
  engagement: string[];
  max_continuous_minutes: number;
  approval: string;
}

export interface ObservationState {
  level: { code: string; display: string; reason: string; since: string; by: string } | null;
  next_entry_due: string | null;
  overdue: boolean;
  observer: { name: string; gender: string; since: string } | null;
  rotation_due: string | null;
  rotation_overdue: boolean;
  /** The latest observation set this episode (usually from triage), read-only. */
  latest_vitals?: {
    at: string;
    by: string;
    values: Record<string, string | null>;
    ews: string;
  } | null;
  entries: {
    id: string;
    at: string;
    location: string;
    engagement: string;
    note: string;
    by: string;
  }[];
}

export const getObservationConfig = (t: string) =>
  apiRequest<ObservationConfig>("/care/observation/config/", { accessToken: t });
export const getObservation = (t: string, id: string) =>
  apiRequest<ObservationState>(`/care/clients/${id}/observation/`, { accessToken: t });
export const setObservationLevel = (t: string, id: string, level: string, reason: string) =>
  apiRequest<ObservationState>(`/care/clients/${id}/observation/level/`, {
    method: "POST",
    body: { level, reason },
    accessToken: t,
  });
export const handOverObserver = (
  t: string,
  id: string,
  observer_name: string,
  observer_gender: string,
) =>
  apiRequest<ObservationState>(`/care/clients/${id}/observation/handover/`, {
    method: "POST",
    body: { observer_name, observer_gender },
    accessToken: t,
  });
export const addObservationEntry = (
  t: string,
  id: string,
  body: { location: string; engagement: string; note: string },
) =>
  apiRequest<ObservationState>(`/care/clients/${id}/observation/entries/`, {
    method: "POST",
    body,
    accessToken: t,
  });

export type ObservationSetPayload = {
  heart_rate?: number | string;
  systolic_bp?: number | string;
  diastolic_bp?: number | string;
  respiratory_rate?: number | string;
  temperature_c?: number | string;
  spo2?: number | string;
  blood_glucose_mmol?: number | string;
  consciousness?: string;
  supplemental_o2?: boolean;
  not_measured?: Record<string, string>;
};

export const recordObservationSet = (t: string, id: string, body: ObservationSetPayload) =>
  apiRequest<VitalRow & { warnings: string[]; not_measured: Record<string, string> }>(
    `/care/clients/${id}/observation-sets/`,
    { method: "POST", body, accessToken: t },
  );

export const getSbar = (t: string, id: string) =>
  apiRequest<{ text: string }>(`/care/clients/${id}/sbar/`, { accessToken: t });

export interface PrescribingCheck {
  blocking: string[];
  warnings: string[];
  not_checked: string[];
}
/** `drugCode` lets the allergy check match by ingredient code as well as by name. */
export const checkPrescribing = (t: string, id: string, drug: string, drugCode?: string) =>
  apiRequest<PrescribingCheck>(`/care/clients/${id}/prescribing-checks/`, {
    method: "POST",
    body: { drug, drug_code: drugCode ?? "" },
    accessToken: t,
  });

export interface MarEntry {
  id: string;
  /** The prescription item (order) this dose belongs to, "" for an unlinked row. */
  order: string;
  drug: string;
  dose: string;
  scheduled_time: string;
  status: string;
  /** "order-ended": not yet recorded, and its order is held, stopped or entered in error. */
  state: "given" | "declined" | "withheld" | "future" | "due" | "late" | "missed" | "order-ended";
  is_prn: boolean;
  prn_indication: string;
  controlled_drug: boolean;
  witness_name: string;
  own_supply: boolean;
  notes: string;
  effect: string;
  administered_at: string | null;
  by: string;
  prn_max_override_reason: string;
  allergy_override_reason?: string;
  /** Why a regular dose was given sooner than the time between its rounds. */
  early_dose_reason?: string;
}
export interface MedicationOrder {
  id: string;
  drug_code: string;
  drug: string;
  /** The drug-index entry's kind (PRODUCT / INGREDIENT / LOCAL). */
  drug_kind: DrugKind;
  dose: string;
  route: string;
  frequency: string;
  is_prn: boolean;
  prn_max_per_24h: number | null;
  indication: string;
  controlled_drug: boolean;
  findings: { level: "HARD" | "WARN"; text: string }[];
  allergy_override_reason: string;
  prescribed_by: string;
  prescribed_at: string;
  order_type: "PRESCRIPTION" | "PRN" | "TELEPHONE";
  cosigned_by: string;
  cosigned_at: string | null;
  /** Telephone / PRN orders: awaiting a senior clinician, confirmed, or declined. */
  confirmation: {
    state: "" | "AWAITING" | "CONFIRMED" | "DECLINED";
    reason?: string;
    /** AWAITING: the open co-sign request, to sign or decline. */
    request_id?: string;
  };
  /** Telephone order: the prescriber who gave it (only they confirm it). */
  authorised_by: string;
  /** Whether the pharmacy may dispense it yet (prescribing panel only). */
  payment?: OrderClearance;
  /** R4 MedicationRequest.status: only an active order is given or dispensed. */
  status: MedicationOrderStatus;
  /** R4 statusReason: the served reason's display, or "Replaced by a new order". */
  status_reason: string;
  status_changed_by: string;
  status_changed_at: string | null;
  /** R4 dispenseRequest.quantity — the most the pharmacy may supply in total. */
  dispense_quantity: number | null;
  /** Structured dose (R4 doseQuantity), or null / "" for a dose written as text. */
  dose_value: string | null;
  dose_unit: string;
  /** The order this one replaced (R4 priorPrescription), or "". */
  replaces: string;
  /** Course length in days (R4 timing.repeat.boundsDuration), or null: until stopped. */
  duration_days: number | null;
  /** When the course ends; the order then becomes "completed". */
  ends_at: string | null;
  /** A depot order's interval in days, else null. */
  interval_days: number | null;
  first_due_on: string | null;
  /** An active depot order's next dose date. */
  next_due_on: string | null;
}
export type MedicationOrderStatus =
  "active" | "on-hold" | "stopped" | "entered-in-error" | "completed";
export const ORDER_STATUS_LABEL: Record<MedicationOrderStatus, string> = {
  active: "Active",
  "on-hold": "On hold",
  stopped: "Stopped",
  "entered-in-error": "Entered in error",
  completed: "Course complete",
};
export interface OrderStatusChange {
  from: MedicationOrderStatus;
  to: MedicationOrderStatus;
  reason_code: string;
  reason: string;
  note: string;
  by: string;
  at: string;
}
export type OrderStatusAction = "hold" | "resume" | "stop" | "entered_in_error";
export interface MarOrder extends MedicationOrder {
  /** Today's dose times; `entry` is null until the dose is charted. */
  slots: { time: string; entry: string | null; state: MarEntry["state"] }[];
  /** PRN only: doses given in the last 24 h, and whether the written maximum is reached. */
  given_24h: number | null;
  at_max: boolean;
  /** Allergies recorded after the order was placed that match it: giving a
   * dose needs the clinical reason (allergy_override_reason). */
  allergy_alerts: string[];
}
export interface MarState {
  admission: string | null;
  orders: MarOrder[];
  entries: MarEntry[];
  pending_effects: MarEntry[];
  /** Clinical staff who may witness a controlled-drug dose. */
  witnesses?: { id: string; name: string }[];
}
export interface DoseDocumentation {
  outcome: "ADMINISTERED" | "REFUSED" | "WITHHELD";
  notes?: string;
  prn_indication?: string;
  /** The witness's user id, from MarState.witnesses (controlled drugs). */
  witness?: string;
  own_supply?: boolean;
  override_reason?: string;
  allergy_override_reason?: string;
  /** Asked for when a regular dose comes too soon after the last one. */
  early_reason?: string;
}
export const getMar = (t: string, id: string) =>
  apiRequest<MarState>(`/care/clients/${id}/mar/`, { accessToken: t });
export const administerDose = (t: string, entryId: string, body: DoseDocumentation) =>
  apiRequest<MarState>(`/care/mar/${entryId}/administer/`, {
    method: "POST",
    body,
    accessToken: t,
  });
/** A dose against an order — at one of today's dose times (`slot`), or unscheduled when `slot` is blank. */
export const administerOrder = (
  t: string,
  patientId: string,
  orderId: string,
  body: DoseDocumentation & { slot?: string },
) =>
  apiRequest<MarState>(`/care/clients/${patientId}/mar/orders/${orderId}/administer/`, {
    method: "POST",
    body,
    accessToken: t,
  });

export interface PrescribingState {
  allergy_status: string;
  allergy_text: string;
  /** Allergy status unknown — no order may be placed. */
  locked: boolean;
  can_prescribe: boolean;
  is_senior: boolean;
  frequencies: string[];
  /** The depot frequencies, which need a first due date. */
  interval_frequencies: string[];
  /** Medicines the pharmacy marked controlled: their orders are always controlled. */
  controlled_drugs: string[];
  /** Served UCUM dose units (medication-dose-unit). */
  dose_units: { code: string; display: string }[];
  max_course_days: number;
  /** Prescribers who can be named as giving a telephone order. */
  prescribers: { id: string; name: string }[];
  /** `can_confirm`: a senior clinician who did not place the order. */
  orders: (MedicationOrder & {
    can_confirm: boolean;
    /** A prescriber: may hold, resume or stop it. */
    can_change_status: boolean;
    /** The person who placed it, or a senior: may mark it entered in error. */
    can_mark_error: boolean;
    /** Units handed over against it, reversals excluded. */
    dispensed: number;
    history: OrderStatusChange[];
  })[];
  /** PRN doses given to the client in the last 14 days, newest first. */
  prn_given: PrnDoseGiven[];
  /** How this client's medicines are paid for (shown before an order is placed). */
  payment: OrderClearance;
}
/** A PRN dose given, from the MAR (R4 MedicationAdministration). */
export interface PrnDoseGiven {
  id: string;
  order: string;
  drug: string;
  dose: string;
  route: string;
  given_at: string;
  given_by: string;
  reason: string;
  effect: string;
  effect_recorded_at: string | null;
  over_max_reason: string;
}
export interface OrderPayload {
  /** One id per order being placed, so a double click or a retry places it once. */
  client_request_id?: string;
  drug: string;
  dose: string;
  route: string;
  frequency: string;
  is_prn: boolean;
  prn_max_per_24h?: number;
  indication: string;
  controlled_drug: boolean;
  acknowledged_warnings: boolean;
  override_reason?: string;
  order_type?: "PRESCRIPTION" | "PRN" | "TELEPHONE";
  authorised_by?: string;
  /** Optional: the most the pharmacy may supply in total. */
  dispense_quantity?: number;
  /** The order this one replaces; it is stopped when this one is placed. */
  replaces?: string;
  /** Course length in days; omit to run until stopped. */
  duration_days?: number;
  /** A depot order: the date its first dose is due (YYYY-MM-DD). */
  first_due_on?: string;
  /** Structured dose: amount and a UCUM code from `dose_units`; `dose` is then written by the server. */
  dose_value?: string;
  dose_unit?: string;
}
/** A depot injection due within a week, or overdue (care/depots/). */
export interface DepotDue {
  order: string;
  patient_id: string;
  patient: string;
  drug: string;
  dose: string;
  route: string;
  frequency: string;
  due_on: string;
  days_overdue: number;
  controlled_drug: boolean;
  /** A telephone / PRN order not yet confirmed: it can't be given yet. */
  awaiting_confirmation?: boolean;
  confirmation: MedicationOrder["confirmation"];
  admitted: boolean;
  prescribed_by: string;
  witnesses: { id: string; name: string }[];
}
export const getDepotsDue = (t: string) =>
  apiRequest<{ due: DepotDue[]; within_days: number }>(`/care/depots/`, { accessToken: t });
export const recordDepot = (
  t: string,
  patientId: string,
  orderId: string,
  body: {
    outcome: "ADMINISTERED" | "REFUSED" | "WITHHELD";
    notes?: string;
    witness?: string;
    allergy_override_reason?: string;
  },
) =>
  apiRequest<{ entry: string; status: string; next_due_on: string | null }>(
    `/care/clients/${patientId}/depots/${orderId}/administer/`,
    { method: "POST", accessToken: t, body },
  );
export const getPrescribing = (t: string, id: string) =>
  apiRequest<PrescribingState>(`/care/clients/${id}/prescribing/`, { accessToken: t });
export const placeOrder = (t: string, id: string, body: OrderPayload) =>
  apiRequest<PrescribingState>(`/care/clients/${id}/prescribing/`, {
    method: "POST",
    body,
    accessToken: t,
  });
/** Hold, resume, stop or mark entered in error (reason: medication-order-status-reason). */
export const changeOrderStatus = (
  t: string,
  id: string,
  body: { action: OrderStatusAction; reason?: string; note?: string },
) =>
  apiRequest<PrescribingState>(`/care/prescriptions/${id}/status/`, {
    method: "POST",
    body,
    accessToken: t,
  });
export const cosignPrescription = (t: string, id: string) =>
  apiRequest<PrescribingState>(`/care/prescriptions/${id}/cosign/`, {
    method: "POST",
    accessToken: t,
  });
export const recordPrnEffect = (t: string, entryId: string, effect: string) =>
  apiRequest<MarState>(`/care/mar/${entryId}/effect/`, {
    method: "POST",
    body: { effect },
    accessToken: t,
  });

export interface RestrictiveEpisode {
  id: string;
  kind: string;
  kind_display: string;
  de_escalation: string[];
  authorised_by: string;
  start_at: string;
  end_at: string | null;
  injury_check: string;
  incident_reference: string;
  client_debrief_at: string | null;
  staff_debrief_held: boolean;
  senior_review_due: boolean;
  recorded_by: string;
  /** Co-signature request raised because the authoriser is not a senior clinician. */
  cosign_status: CosignRow["status"] | null;
  checks: { id: string; label: string; due_at: string; done_at: string | null; done_by: string }[];
}
export const listRestrictive = (t: string, id: string) =>
  apiRequest<{
    results: RestrictiveEpisode[];
    de_escalation_options: string[];
    authorisers: { id: string; name: string; senior: boolean }[];
  }>(`/care/clients/${id}/restrictive-practice/`, { accessToken: t });
export const recordRestrictive = (t: string, id: string, body: Record<string, unknown>) =>
  apiRequest<RestrictiveEpisode>(`/care/clients/${id}/restrictive-practice/`, {
    method: "POST",
    body,
    accessToken: t,
  });
export const completeRestrictiveCheck = (t: string, checkId: string) =>
  apiRequest<RestrictiveEpisode>(`/care/restrictive-checks/${checkId}/done/`, {
    method: "POST",
    accessToken: t,
  });
export const endRestrictive = (t: string, id: string, endAt?: string) =>
  apiRequest<RestrictiveEpisode>(`/care/restrictive-practice/${id}/end/`, {
    method: "POST",
    body: endAt ? { end_at: endAt } : {},
    accessToken: t,
  });
export const debriefRestrictive = (t: string, id: string) =>
  apiRequest<RestrictiveEpisode>(`/care/restrictive-practice/${id}/debrief/`, {
    method: "POST",
    accessToken: t,
  });

// ── attention, proposals, capacity, consent, notes, episode outcome ──

export interface AttentionAlert {
  key: string;
  severity: "high" | "medium" | "info";
  text: string;
  source: string;
}
export interface AttentionItem {
  key: string;
  category: string;
  text: string;
  due_at: string | null;
  overdue: boolean;
}
export interface MyTask extends AttentionItem {
  patient_id: string;
  /** Where opening the task goes: the screen the work is done on. */
  link?: string;
  patient: string;
  kind?: string;
  /** Why it is this clinician's: "Your client", "Assigned to you", "Your team · <role>", "Decision for you". */
  why?: string;
  /** A care-plan action you are responsible for: not started, being delivered, or done. */
  state?: "assigned" | "in_progress" | "completed";
}
export interface RiskProposalRow {
  id: string;
  source: string;
  row: string;
  option: string;
  status: "PROPOSED" | "ADDED" | "DEFERRED" | "DISMISSED";
  reason: string;
  created_at: string;
  decided_at: string | null;
  decided_by: string;
}
export interface CapacityRow {
  id: string;
  decision: string;
  other_decision: string;
  understand: string;
  retain: string;
  weigh: string;
  communicate: string;
  outcome: string;
  reassess_by: string | null;
  note: string;
  assessed_by: string;
  assessed_at: string;
}
/** One on-screen signature on a consent (documents.PartySignature). */
export interface PartySignatureRow {
  id: string;
  role: "CLIENT" | "GUARDIAN" | "SUBSTITUTE" | "RELATED_PERSON" | "APPLICANT" | "WITNESS";
  role_label: string;
  signer_name: string;
  relationship: string;
  method: "DRAWN" | "UNABLE" | "REFUSED";
  method_label: string;
  /** Why they could not, or would not, sign (UNABLE / REFUSED). */
  unable_reason: string;
  captured_at: string;
  captured_by: string;
  /** False once the content it was signed on has changed. */
  current: boolean;
}
/** A party's signature as sent: the drawn PNG, or why they could not sign. */
export interface SignatureInput {
  image?: string;
  unable_reason?: string;
  refused_reason?: string;
  name?: string;
  relationship?: string;
  related_person_id?: string;
}
export interface VisitConsentRow {
  id: string;
  scope: string;
  scope_label: string;
  scope_detail: string;
  party: string;
  method: string;
  given_by_name: string;
  warnings: string[];
  recorded_at: string;
  recorded_by: string;
  completed_at: string | null;
  open_deferred: boolean;
  signatures: PartySignatureRow[];
}
export interface ProgressNoteRow {
  id: string;
  note_type: string;
  /** The type's label, inactive types (archived v3 SOAP notes) included. */
  note_type_display: string;
  text: string;
  status: "DRAFT" | "SIGNED";
  amends: string | null;
  author: string;
  /** Only the author may re-open, edit or sign a draft. */
  author_id: string | null;
  created_at: string;
  signed_at: string | null;
}

export const getAttention = (t: string, id: string) =>
  apiRequest<{ alerts: AttentionAlert[]; items: AttentionItem[] }>(
    `/care/clients/${id}/attention/`,
    { accessToken: t },
  );
export const getMyTasks = (t: string) =>
  apiRequest<{ results: MyTask[] }>("/care/my-tasks/", { accessToken: t });
export const getProposals = (t: string, id: string) =>
  apiRequest<{ results: RiskProposalRow[] }>(`/care/clients/${id}/proposals/`, { accessToken: t });
export const decideProposal = (
  t: string,
  proposalId: string,
  action: "ADD" | "DEFER" | "DISMISS",
  reason = "",
) =>
  apiRequest<RiskProposalRow>(`/care/proposals/${proposalId}/decision/`, {
    method: "POST",
    body: { action, reason },
    accessToken: t,
  });
export const getCapacity = (t: string, id: string) =>
  apiRequest<{ current: CapacityRow[]; history: CapacityRow[] }>(`/care/clients/${id}/capacity/`, {
    accessToken: t,
  });
export const recordCapacity = (t: string, id: string, body: Record<string, unknown>) =>
  apiRequest<CapacityRow>(`/care/clients/${id}/capacity/`, {
    method: "POST",
    body,
    accessToken: t,
  });
export const getVisitConsents = (t: string, id: string) =>
  apiRequest<{ results: VisitConsentRow[] }>(`/care/clients/${id}/visit-consents/`, {
    accessToken: t,
  });
export const recordVisitConsent = (t: string, id: string, body: Record<string, unknown>) =>
  apiRequest<VisitConsentRow>(`/care/clients/${id}/visit-consents/`, {
    method: "POST",
    body,
    accessToken: t,
  });
export const completeDeferredConsent = (
  t: string,
  consentId: string,
  body: {
    party: "PATIENT" | "GUARDIAN" | "SUBSTITUTE";
    given_by_name?: string;
    signatures: { party: SignatureInput; witness: SignatureInput };
  },
) =>
  apiRequest<VisitConsentRow>(`/care/visit-consents/${consentId}/complete/`, {
    method: "POST",
    body,
    accessToken: t,
  });
export const getNotes = (t: string, id: string) =>
  apiRequest<{ results: ProgressNoteRow[] }>(`/care/clients/${id}/notes/`, { accessToken: t });
export const createNote = (
  t: string,
  id: string,
  body: { note_type: string; text: string; amends?: string },
) =>
  apiRequest<ProgressNoteRow>(`/care/clients/${id}/notes/`, {
    method: "POST",
    body,
    accessToken: t,
  });
export const saveNote = (t: string, noteId: string, text: string) =>
  apiRequest<ProgressNoteRow>(`/care/notes/${noteId}/`, {
    method: "PUT",
    body: { text },
    accessToken: t,
  });
export const signNote = (t: string, noteId: string) =>
  apiRequest<ProgressNoteRow>(`/care/notes/${noteId}/`, {
    method: "POST",
    body: {},
    accessToken: t,
  });
export const closeEpisode = (
  t: string,
  id: string,
  body: { outcome: string; destination?: string; reason?: string },
) =>
  apiRequest<{ episode: string; outcome: string }>(`/care/clients/${id}/episode-outcome/`, {
    method: "POST",
    body,
    accessToken: t,
  });
export const startNewEpisode = (t: string, id: string, presenting = "") =>
  apiRequest<{ episode: string }>(`/care/clients/${id}/new-episode/`, {
    method: "POST",
    body: { presenting },
    accessToken: t,
  });

// ── therapy, OAT, labs, legal forms, module recommendations, missed appointments ──
export interface TherapySessionRow {
  id: string;
  n: number;
  at: string;
  /** INDIVIDUAL or FAMILY — each Interventions module lists its own. */
  session_type?: string;
  by: string;
  notes: string;
  homework: string;
  activity: string;
  measure: { score_id: string; instrument: string; name: string; total: number } | null;
  has_process_notes: boolean;
  withheld?: boolean;
  /** Present only for roles that may see restricted content. */
  process_notes?: string;
  /** The structured psychotherapy note (psychotherapyNoteApi), when written through it. */
  note_id: string | null;
}
export interface TherapyEpisodeRow {
  id: string;
  /** Course type, set by where therapy is delivered: INDIVIDUAL or FAMILY. */
  modality: "INDIVIDUAL" | "FAMILY";
  planned_sessions: number | null;
  frequency: string;
  trauma_phase: number | null;
  confidentiality_agreed: boolean;
  consent_to_record: boolean;
  under_supervision: boolean;
  ended: boolean;
  activity: string;
  activity_title: string;
  sessions: TherapySessionRow[];
}
export interface TherapyState {
  results: TherapyEpisodeRow[];
  link_options: {
    id: string;
    title: string;
    goal: string;
    action_key?: string;
    status?: string;
    planned_sessions?: number | null;
    /** The care plan's open goals for this action. */
    goals?: string[];
  }[];
  can_view_process_notes: boolean;
}
export interface OatState {
  enrolments: {
    id: string;
    medicine: string;
    clinic: string;
    status: string;
    prescribed_dose: string;
    supervised_dispensing: boolean;
    status_reason: string;
  }[];
  naloxone: {
    id: string;
    outcome: string;
    quantity: number | null;
    training_given: boolean;
    at: string;
  }[];
}
export interface LabsState {
  orders: {
    id: string;
    code: string;
    name: string;
    status: string;
    /** R4 request-priority code: routine | urgent | asap | stat. */
    priority: string;
    reason: string;
    ordered_at: string;
    ordered_by: string;
    cancelled_at: string | null;
    cancelled_by: string;
    cancel_reason: string;
    specimens: {
      id: string;
      barcode: string;
      collected_at: string;
      rejected: boolean;
      rejected_reason: string;
      rejected_note: string;
      rejected_at: string | null;
    }[];
  }[];
  results: {
    id: string;
    order: string;
    code: string;
    name: string;
    value: string;
    unit: string;
    reference_range: string;
    abnormal: boolean;
    critical: boolean;
    interpretation: string;
    recorded_at: string;
    ordered_at: string;
    ordered_by: string;
    acknowledged: boolean;
    acknowledged_by: string;
    acknowledged_at: string | null;
    /** Abnormal, critical or a correction, and not yet acknowledged. */
    needs_acknowledging: boolean;
    /** The earlier validated result this one corrects. */
    corrects: { value: string; unit: string; interpretation: string; reason: string } | null;
    /** A correction is entered and waiting for laboratory validation. */
    correction_pending: boolean;
  }[];
  order_sets: Record<string, string[]>;
  /** Abnormal-result acknowledgement is for prescribers only. */
  can_acknowledge: boolean;
}
const post = (t: string, path: string, body: unknown = {}) =>
  apiRequest<Record<string, unknown>>(path, { method: "POST", body, accessToken: t });
export const getTherapy = (t: string, id: string) =>
  apiRequest<TherapyState>(`/care/clients/${id}/therapy/`, { accessToken: t });
export const startTherapy = (t: string, id: string, body: Record<string, unknown>) =>
  post(t, `/care/clients/${id}/therapy/`, body);
export const setPlannedSessions = (t: string, episodeId: string, planned: number | null) =>
  apiRequest<{ planned_sessions: number | null }>(`/care/therapy/${episodeId}/plan/`, {
    method: "PATCH",
    body: { planned_sessions: planned },
    accessToken: t,
  });
export const agreeConfidentiality = (t: string, episodeId: string) =>
  post(t, `/care/therapy/${episodeId}/confidentiality/`);
export const getOat = (t: string, id: string) =>
  apiRequest<OatState>(`/care/clients/${id}/oat/`, { accessToken: t });
export const referOat = (t: string, id: string, body: Record<string, unknown>) =>
  post(t, `/care/clients/${id}/oat/`, body);
export const updateOatStatus = (t: string, oatId: string, body: Record<string, unknown>) =>
  post(t, `/care/oat/${oatId}/status/`, body);
export const recordNaloxone = (t: string, id: string, body: Record<string, unknown>) =>
  post(t, `/care/clients/${id}/naloxone/`, body);
export const getLabs = (t: string, id: string) =>
  apiRequest<LabsState>(`/care/clients/${id}/labs/`, { accessToken: t });
export const orderLabs = (
  t: string,
  id: string,
  codes: string[],
  extra: { priority?: string; reason?: string } = {},
) => post(t, `/care/clients/${id}/labs/`, { codes, ...extra });
export const cancelLabOrder = (t: string, orderId: string, reason: string) =>
  post(t, `/care/labs/orders/${orderId}/cancel/`, { reason });
export const correctLabResult = (
  t: string,
  resultId: string,
  body: {
    value: string;
    interpretation: "NORMAL" | "ABNORMAL" | "CRITICAL";
    reason: string;
    unit?: string;
    reference_range?: string;
  },
) => post(t, `/care/labs/results/${resultId}/correct/`, body);
export const acknowledgeLab = (t: string, resultId: string, note = "") =>
  post(t, `/care/labs/results/${resultId}/acknowledge/`, { note });
export const enterLabResult = (
  t: string,
  orderId: string,
  body: {
    value: string;
    interpretation: "NORMAL" | "ABNORMAL" | "CRITICAL";
    unit?: string;
    reference_range?: string;
  },
) =>
  apiRequest<LabsState>(`/care/labs/orders/${orderId}/result/`, {
    method: "POST",
    body,
    accessToken: t,
  });
export const markAppointmentMissed = (t: string, apptId: string, reason: string) =>
  post(t, `/care/appointments/${apptId}/missed/`, { reason });
export const markRecontacted = (t: string, apptId: string) =>
  post(t, `/care/appointments/${apptId}/recontacted/`);

export interface WardBoardRow {
  patient_id: string;
  patient: string;
  bed: string;
  ward: string;
  day: number;
  legal_status: string;
  observation: string;
  ews: string;
  ews_trend: "rising" | "improving" | "steady" | null;
  withdrawal: Record<string, { score: number; band: string }>;
  next_mdt: string | null;
  due_within_hour: number;
}
export const getWardBoardTable = (t: string) =>
  apiRequest<{ results: WardBoardRow[] }>("/care/ward-board/", { accessToken: t });

/** The organisation's approved assessments (trauma, benzodiazepine withdrawal). */
export interface ApprovedAssessmentPurpose {
  purpose: "TRAUMA" | "BENZO_WITHDRAWAL";
  title: string;
  what: string;
  options: { code: string; name: string; confirm: string }[];
  instrument: string;
  clinical_lead: string;
  approved_by: string;
  approved_at: string | null;
}

export interface ApprovedAssessments {
  purposes: ApprovedAssessmentPurpose[];
  attest: string;
  can_edit: boolean;
}

export function getApprovedAssessments(accessToken: string) {
  return apiRequest<ApprovedAssessments>("/care/approved-assessments/", { accessToken });
}

export function approveAssessment(
  accessToken: string,
  body: {
    purpose: string;
    instrument: string;
    clinical_lead?: string;
    attest?: boolean;
    confirm?: boolean;
  },
) {
  return apiRequest<ApprovedAssessments>("/care/approved-assessments/", {
    method: "PUT",
    body,
    accessToken,
  });
}

/** One labelled value in the client report. */
export interface ReportRow {
  label: string;
  value: string;
}

export interface ClientReportTriage {
  id: string;
  /** The signed assessment, for its full printout; "" when not signed. */
  assessment_id: string;
  /** Every recorded answer, by section, in the signed form's wording. */
  answers: { title: string; rows: ReportRow[] }[];
  rules_version: string;
  arrival_on: string;
  status: string;
  presenting_concern: string;
  priority: PriorityOrBlank;
  priority_label: string;
  signed: boolean;
  signed_on: string;
  signed_by: string;
  recommendation: string;
  recommendation_reasons: string;
  final_priority: string;
  override_reason: string;
  findings: string[];
  alerts: string[];
  rechecks: {
    version: number;
    signed_on: string;
    signed_by: string;
    change: string;
    distress: string;
    note: string;
  }[];
}

export interface ClientReportIntake {
  id: string;
  version: number;
  status: string;
  completeness: string;
  saved_on: string;
  signed_on: string;
  signed_by: string;
  author: string;
  presenting_concern: string;
  history: string;
  risk_level: string;
  risk_notes: string;
  formulation: string;
  clinical_decision: string;
  outstanding: string[];
  sections: { title: string; rows: ReportRow[] }[];
}

export interface ClientReportRecord {
  id: string;
  kind: "delivery" | "session";
  on: string;
  provider: string;
  title: string;
  note: string;
  response: string;
  outcome: string;
  next_action: string;
  details: ReportRow[];
  restricted?: string;
}

/** Everything recorded for a client, compiled read-only by the server
 * (care_pathway/client_report.py), shaped by what the reader may see. */
export interface ClientReport {
  reference: string;
  generated_on: string;
  generated_by: string;
  client: {
    id: string;
    name: string;
    preferred_name: string;
    citramac_number: string;
    age: number | null;
    sex: string;
    date_of_birth: string;
    identity_label: string;
  };
  registration: {
    registered_at: string | null;
    registered_on: string;
    branch: string;
    setting: string;
    setting_label: string;
    ward: string;
    bed: string;
    payer: string;
    phone: string;
    email: string;
    address: string;
    addresses: PatientAddressRow[];
    national_id: string;
    preferred_language: string;
    marital_status: string;
    occupation: string;
    next_of_kin: string;
    next_of_kin_relationship: string;
    next_of_kin_phone: string;
    referral_source: string;
  };
  episode: {
    status_label: string;
    started_on: string;
    ended_on: string;
    care_manager: string;
    branch: string;
    presenting_problems: string;
  } | null;
  clinical: {
    priority: PriorityOrBlank;
    priority_label: string;
    clinician: string;
    team: string;
    diagnoses: {
      code: string;
      label: string;
      kind: string;
      status: string;
      certainty: string;
      noted_on: string;
    }[];
    allergies: { substance: string; reaction: string; severity: string; verified: string }[];
    medicines: {
      drug: string;
      dose: string;
      route: string;
      frequency: string;
      duration: string;
      prescribed_by: string;
      prescribed_on: string;
    }[];
    alerts: { code: string; label: string; raised_on: string }[];
  };
  care_plan: {
    version: number;
    confirmed_on: string;
    confirmed_by: string;
    goals: string;
    review_date: string;
    care_coordinator: string;
    client_agreement: string;
    what_matters: string;
    rationale: string;
  } | null;
  triages: ClientReportTriage[];
  intakes: ClientReportIntake[];
  mse: { recorded_on: string; recorded_by: string; fields: ReportRow[]; risk: string[] } | null;
  admissions: {
    id: string;
    admitted_on: string;
    discharged_on: string;
    status: string;
    ward: string;
    bed: string;
    consultant: string;
    reason: string;
    primary_diagnosis: string;
    risks: string[];
    risk_summary: string;
  }[];
  interventions: {
    id: string;
    title: string;
    module: string;
    status_label: string;
    goal: string;
    instructions: string;
    note: { on: string; by: string; text: string } | null;
    records: ClientReportRecord[];
  }[];
  group_sessions: {
    id: string;
    on: string;
    topic: string;
    category: string;
    facilitator: string;
    attendance: string;
    observation: string;
  }[];
  outcomes: {
    summary: {
      instrument: string;
      name: string;
      max: number | null;
      series: { score: number; on: string }[];
      baseline: number;
      baseline_on: string;
      latest: number;
      latest_on: string;
      band: string;
      change: string;
      direction: string;
    }[];
    episode_outcome: {
      outcome: string;
      destination: string;
      reason: string;
      recorded_on: string;
      recorded_by: string;
    } | null;
  };
  discharges: {
    id: string;
    /** False when the reader may not see it in full (no printout then). */
    printable: boolean;
    version: number;
    status: string;
    signed_on: string;
    signed_by: string;
    discharged_on: string;
    restricted: string;
    disposition: string;
    destination: string;
    clinical_status: string;
    treatment_summary: string;
  }[];
  follow_ups: {
    id: string;
    scheduled_for: string;
    reason: string;
    status: string;
    provider: string;
  }[];
  billing: {
    payer: string;
    totals: { services: string; paid: string; outstanding: string };
    services: { on: string; service: string; status: string; amount: string }[];
    invoice: {
      number: string;
      version: number;
      issued_on: string;
      total: string;
      stale: boolean;
    } | null;
    payments: {
      on: string;
      amount: string;
      method: string;
      reference: string;
      received_by: string;
    }[];
    claims: {
      number: string;
      payer: string;
      status: string;
      claimed: string;
      submitted_on: string;
    }[];
  };
  /** Everything that happened, newest first (the client timeline). */
  activity: { at: string; on: string; kind: string; title: string; detail: string }[];
  appointments: { id: string; on: string; type: string; provider: string; status: string }[];
  notes: { id: string; on: string; type: string; by: string; text: string }[];
}

/** The client report; with `episodeId`, the episode record (that episode's work only). */
export function getClientReport(accessToken: string, patientId: string, episodeId?: string) {
  const query = episodeId ? `?episode=${encodeURIComponent(episodeId)}` : "";
  return apiRequest<ClientReport>(`/care/clients/${patientId}/report/${query}`, { accessToken });
}

export interface ClientEpisodeRow {
  id: string;
  open: boolean;
  status_label: string;
  started_at: string;
  ended_at: string | null;
  branch: string;
  care_coordinator: string;
  outcome: string;
}

/** The client's episodes of care, newest first. */
export function listClientEpisodes(accessToken: string, patientId: string) {
  return apiRequest<{ results: ClientEpisodeRow[] }>(`/care/clients/${patientId}/episodes/`, {
    accessToken,
  });
}

// ── Facility settings (meeting 2026-12-18, item 33) ──

export interface WaitingArea {
  code: string;
  display: string;
  active: boolean;
  standard: boolean;
}

export interface FacilitySettings {
  waiting_areas: WaitingArea[];
  default_patient_category: string;
  patient_categories: { code: string; display: string }[];
  changed_by: string;
  changed_at: string | null;
  can_edit: boolean;
}

export const getFacilitySettings = (t: string) =>
  apiRequest<FacilitySettings>("/care/facility-settings/", { accessToken: t });

export const updateFacilitySettings = (
  t: string,
  body: {
    waiting_areas?: { code?: string; display: string; active: boolean }[];
    default_patient_category?: string;
  },
) =>
  apiRequest<FacilitySettings>("/care/facility-settings/", {
    method: "PUT",
    body,
    accessToken: t,
  });
