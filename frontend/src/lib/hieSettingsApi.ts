import { apiRequest } from "./apiClient";

// Mirrors apps.tenancy's PlatformHieSettingsSerializer and the
// PlatformHie*View endpoints — Super Admin "DHA / SHA Integration" screen.

export type HieEnvironment = "sandbox" | "production";

export interface PlatformHieSettings {
  environment: HieEnvironment;
  base_url: string;
  client_id: string;
  has_credentials: boolean;
  /** Where the service account in use comes from: saved here, the server environment, or none. */
  source: "saved" | "environment" | "none";
  tenant_id: string;
  tenant_code: string;
  public_api_base_url: string;
  /** "" until a public API base URL and a callback token both exist. */
  callback_url: string;
  remittance_path: string;
  remittance_claims_path: string;
  updated_at: string;
  updated_by_name: string;
}

export interface PlatformHieSettingsPayload {
  environment?: HieEnvironment;
  base_url?: string;
  client_id?: string;
  /** Write-only; omit (or blank) to keep the saved secret. */
  client_secret?: string;
  remove_client_secret?: boolean;
  tenant_id?: string;
  tenant_code?: string;
  public_api_base_url?: string;
  rotate_callback_token?: boolean;
  remittance_path?: string;
  remittance_claims_path?: string;
}

/** One branch's Facility Registry answer from "Test connection" — the registry's own words. */
export interface HieFacilityResult {
  branch: string;
  organization: string;
  status: "VERIFIED" | "NOT_FOUND" | "ERROR" | "";
  status_label?: string;
  checked_at?: string | null;
  problem: string;
  official_name?: string;
  fr_code?: string;
  fid_code?: string;
  keph_level?: string;
  facility_type?: string;
  license_status?: string;
  license_end?: string;
  sha_contract_status?: string;
  sha_contract_end?: string;
  sha_operational_status?: string;
}

export interface HieTestResult {
  success: boolean;
  message: string;
  /** Configuration that signed in but looks wrong (e.g. not https, path not ending /api/v1). */
  warnings?: string[];
  duration_ms?: number;
  facilities: HieFacilityResult[];
}

export interface HieCallbackEntityResult {
  entity_type: string;
  /** "already registered" | "registered" | "repaired" | "failed" */
  status: string;
  /** What was changed at the HIE, e.g. "resumed the paused endpoint". */
  actions?: string[];
  endpoint_id?: string;
  operation_id?: string;
  error?: string;
}

/** One entity type's read-only callback health check against the HIE's own records. */
export interface HieCallbackCheck {
  entity_type: string;
  healthy: boolean;
  problems: string[];
  endpoint_id?: string;
  operation_id?: string;
  checked_at?: string;
}

export type HieCallbackCheckBranch =
  { branch: string; checks: HieCallbackCheck[] } | { branch: string; error: string };

export type HieCallbackBranchResult =
  { branch: string; results: HieCallbackEntityResult[] } | { branch: string; error: string };

/** A DHA service, as the log groups its calls (ShaTransactionLog.SERVICES). */
export interface HieService {
  key: string;
  label: string;
}

export interface HieTransaction {
  id: string;
  /** "HIE log xxxxxxxx" — what staff are shown in an error message. */
  reference?: string;
  at: string;
  /** Key of the DHA service the call belongs to (HieService.key). */
  service?: string;
  type: string;
  method: string;
  endpoint: string;
  /** INTERRUPTED: still pending long after the process stopped — outcome unknown. */
  status: "SUCCESS" | "FAILED" | "PENDING" | "INTERRUPTED";
  http_status: number | null;
  trace_id: string;
  error: string;
  duration_ms: number | null;
  /** Automatic repeats of this call after a connection failure or retryable answer. */
  retries?: number;
  organization?: string;
  branch?: string;
  /** Who made the call; empty for scheduled work (the SHR outbox). */
  actor?: string;
  /** The API request (X-Request-ID) the call was made in; matches the audit log. */
  request_id?: string;
}

/** The connection guard: after repeated connection failures HIE calls pause briefly. */
export interface HieConnectionState {
  recent_failures: number;
  paused_for_seconds: number;
}

export interface HieLogFilters {
  service?: string;
  status?: "SUCCESS" | "FAILED" | "PENDING" | "INTERRUPTED" | "";
  /** Only the last N days. */
  days?: string;
  /** A DHA trace id, the "HIE log xxxxxxxx" reference shown to staff, or part of an endpoint. */
  q?: string;
}

export function getPlatformHieSettings(accessToken: string) {
  return apiRequest<PlatformHieSettings>("/platform/hie-settings/", { accessToken });
}

export function updatePlatformHieSettings(
  accessToken: string,
  payload: PlatformHieSettingsPayload,
) {
  return apiRequest<PlatformHieSettings>("/platform/hie-settings/", {
    method: "PATCH",
    body: payload,
    accessToken,
  });
}

export function testPlatformHieSettings(accessToken: string) {
  return apiRequest<HieTestResult>("/platform/hie-settings/test/", {
    method: "POST",
    accessToken,
  });
}

export function registerHieCallbacks(accessToken: string) {
  return apiRequest<{ branches: HieCallbackBranchResult[] }>(
    "/platform/hie-settings/register-callbacks/",
    { method: "POST", accessToken },
  );
}

export function checkHieCallbacks(accessToken: string) {
  return apiRequest<{ branches: HieCallbackCheckBranch[] }>(
    "/platform/hie-settings/register-callbacks/",
    { accessToken },
  );
}

export function getHieTransactionLog(accessToken: string, filters: HieLogFilters = {}) {
  const params = new URLSearchParams();
  if (filters.service) params.set("service", filters.service);
  if (filters.status) params.set("status", filters.status);
  if (filters.days) params.set("days", filters.days);
  // Staff quote a reference as shown to them: "(trace <id>)" or "HIE log <id>".
  const q = (filters.q ?? "")
    .trim()
    .replace(/^\(+|\)+$/g, "")
    .trim()
    .replace(/^(?:HIE\s+log|trace)\s+/i, "")
    .trim();
  if (q) params.set("q", q);
  const query = params.toString();
  return apiRequest<{
    connection?: HieConnectionState;
    services?: HieService[];
    /** How many calls match; at most `limit` are returned, newest first. */
    count?: number;
    limit?: number;
    transactions: HieTransaction[];
  }>(`/platform/hie-settings/log/${query ? `?${query}` : ""}`, { accessToken });
}
