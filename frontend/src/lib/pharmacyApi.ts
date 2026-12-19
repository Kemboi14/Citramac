import { apiRequest } from "./apiClient";

// Mirrors apps/pharmacy serializers — docs/07-CLINICAL-MODULES-SPEC.md §7.6.

export type DrugKind = "PRODUCT" | "INGREDIENT" | "LOCAL";

export interface DrugIndexEntry {
  code: string;
  generic_name: string;
  form: string;
  strength: string;
  /** PRODUCT / INGREDIENT: Kenya Core codes; LOCAL: not nationally coded. */
  kind: DrugKind;
  kind_label: string;
  /** Name with strength and form, as the server shows it. */
  label: string;
}

/** Short labels for a drug-index entry's kind (apps/dha_interop NationalDrugIndex). */
export const DRUG_KIND_SHORT: Record<DrugKind, string> = {
  PRODUCT: "National product",
  INGREDIENT: "Ingredient",
  LOCAL: "Local, not nationally coded",
};

/** Every word must match. `kinds` narrows the list, e.g. ["INGREDIENT"]. */
export function searchDrugIndex(accessToken: string, query: string, kinds?: DrugKind[]) {
  const kind = kinds?.length ? `&kind=${kinds.join(",")}` : "";
  return apiRequest<DrugIndexEntry[]>(
    `/terminology/drug-index/search/?q=${encodeURIComponent(query)}${kind}`,
    { accessToken },
  );
}

export interface ProductIngredient {
  id: string;
  product: string;
  product_label: string;
  product_kind: DrugKind;
  ingredient: string;
  ingredient_label: string;
  added_by_name: string;
  added_at: string;
  removed_by_name: string;
  removed_at: string | null;
  removal_reason: string;
}

export function listProductIngredients(accessToken: string, product: string) {
  return apiRequest<Paginated<ProductIngredient>>(
    `/pharmacy/product-ingredients/?product=${encodeURIComponent(product)}&include_removed=1`,
    { accessToken },
  );
}

export function addProductIngredient(accessToken: string, product: string, ingredient: string) {
  return apiRequest<ProductIngredient>("/pharmacy/product-ingredients/", {
    method: "POST",
    body: { product, ingredient },
    accessToken,
  });
}

export function removeProductIngredient(accessToken: string, id: string, reason: string) {
  return apiRequest<ProductIngredient>(`/pharmacy/product-ingredients/${id}/remove/`, {
    method: "POST",
    body: { reason },
    accessToken,
  });
}

/** Medicines stocked or prescribed here whose ingredients aren't recorded. */
export function listMedicinesNeedingIngredients(accessToken: string) {
  return apiRequest<DrugIndexEntry[]>("/pharmacy/product-ingredients/needs/", { accessToken });
}

export interface Store {
  id: string;
  name: string;
  store_type: string;
  branch: string | null;
}

export interface Paginated<T> {
  count: number;
  results: T[];
}

export function listStores(accessToken: string) {
  return apiRequest<Paginated<Store>>("/pharmacy/stores/", { accessToken });
}

export interface StockItem {
  id: string;
  store: string;
  drug: string;
  drug_name: string;
  drug_label: string;
  batch_number: string;
  expiry_date: string;
  quantity_on_hand: number;
}

export const STORE_TYPES: { value: string; label: string }[] = [
  { value: "BULK", label: "Bulk store" },
  { value: "SUB_STORE", label: "Sub-store" },
  { value: "WARD", label: "Ward pharmacy" },
  { value: "OUTPATIENT", label: "Outpatient dispensing" },
];

export function createStore(
  accessToken: string,
  body: { name: string; store_type: string; branch: string | null },
) {
  return apiRequest<Store>("/pharmacy/stores/", { method: "POST", body, accessToken });
}

export function listStock(accessToken: string, storeId: string) {
  return apiRequest<Paginated<StockItem>>(
    `/pharmacy/stock-items/?store=${encodeURIComponent(storeId)}&page_size=500`,
    { accessToken },
  );
}

export interface ReceiptLineInput {
  drug: string;
  batch_number: string;
  expiry_date: string;
  quantity: number;
  /** Received in packs: quantity must be packs x the medicine's pack size. */
  packs?: number;
  /** Cost per unit, KES. */
  unit_cost?: string;
}

export interface StockReceipt {
  id: string;
  store: string;
  store_name: string;
  supplier: string;
  reference: string;
  received_on: string;
  note: string;
  received_by_name: string;
  recorded_at: string;
  lines: {
    id: string;
    stock_item: string;
    drug: string;
    drug_name: string;
    batch_number: string;
    expiry_date: string;
    quantity: number;
    packs: number | null;
    unit_cost: string | null;
  }[];
}

export function listReceipts(accessToken: string, storeId: string) {
  return apiRequest<Paginated<StockReceipt>>(
    `/pharmacy/receipts/?store=${encodeURIComponent(storeId)}`,
    { accessToken },
  );
}

/** Receive one delivery. Retrying with the same `client_request_id` records it once. */
export function receiveStock(
  accessToken: string,
  body: {
    store: string;
    supplier: string;
    reference: string;
    received_on: string;
    note: string;
    client_request_id: string;
    lines: ReceiptLineInput[];
  },
) {
  return apiRequest<StockReceipt | Held>("/pharmacy/receipts/", {
    method: "POST",
    body,
    accessToken,
  });
}

/** Reasons for an adjustment (apps/pharmacy StockAdjustment.REASON_CHOICES). */
export const ADJUSTMENT_REASONS: { value: string; label: string; twoWay: boolean }[] = [
  { value: "COUNT_CORRECTION", label: "Stock count correction", twoWay: true },
  { value: "RECEIPT_ERROR", label: "Delivery entered wrongly", twoWay: true },
  { value: "DAMAGED", label: "Damaged", twoWay: false },
  { value: "LOST_OR_STOLEN", label: "Lost or stolen", twoWay: false },
  { value: "EXPIRED_DESTROYED", label: "Expired and destroyed", twoWay: false },
];

export interface StockAdjustment {
  id: string;
  stock_item: string;
  store: string;
  drug_name: string;
  batch_number: string;
  expiry_date: string;
  reason: string;
  reason_label: string;
  quantity: number;
  note: string;
  receipt: string | null;
  receipt_reference: string;
  recorded_by_name: string;
  recorded_at: string;
}

export function listAdjustments(accessToken: string, storeId: string) {
  return apiRequest<Paginated<StockAdjustment>>(
    `/pharmacy/adjustments/?store=${encodeURIComponent(storeId)}`,
    { accessToken },
  );
}

/** Adjust one batch. `quantity` is signed: negative takes stock away. Idempotent on `client_request_id`. */
export function adjustStock(
  accessToken: string,
  body: {
    stock_item: string;
    reason: string;
    quantity: number;
    note: string;
    receipt: string | null;
    client_request_id: string;
  },
) {
  return apiRequest<StockAdjustment | Held>("/pharmacy/adjustments/", {
    method: "POST",
    body,
    accessToken,
  });
}

/** Reasons for a return (apps/pharmacy SupplierReturn.REASON_CHOICES). */
export const RETURN_REASONS: { value: string; label: string }[] = [
  { value: "EXPIRED", label: "Expired or short-dated" },
  { value: "DAMAGED", label: "Damaged" },
  { value: "RECALLED", label: "Recalled by the manufacturer or regulator" },
  { value: "WRONG_ITEM", label: "Not ordered or wrong item" },
  { value: "OTHER", label: "Other" },
];

export interface SupplierReturn {
  id: string;
  store: string;
  store_name: string;
  supplier: string;
  reference: string;
  returned_on: string;
  reason: string;
  reason_label: string;
  note: string;
  receipt: string | null;
  receipt_reference: string;
  returned_by_name: string;
  recorded_at: string;
  lines: {
    id: string;
    stock_item: string;
    drug_name: string;
    batch_number: string;
    expiry_date: string;
    quantity: number;
  }[];
}

export function listReturns(accessToken: string, storeId: string) {
  return apiRequest<Paginated<SupplierReturn>>(
    `/pharmacy/returns/?store=${encodeURIComponent(storeId)}`,
    { accessToken },
  );
}

/** Return stock to a supplier. All lines or none. Idempotent on `client_request_id`. */
export function returnToSupplier(
  accessToken: string,
  body: {
    store: string;
    supplier: string;
    reference: string;
    returned_on: string;
    reason: string;
    note: string;
    receipt: string | null;
    client_request_id: string;
    lines: { stock_item: string; quantity: number }[];
  },
) {
  return apiRequest<SupplierReturn | Held>("/pharmacy/returns/", {
    method: "POST",
    body,
    accessToken,
  });
}

export interface StockTransfer {
  id: string;
  from_store: string;
  from_store_name: string;
  to_store: string;
  to_store_name: string;
  transferred_on: string;
  note: string;
  transferred_by_name: string;
  recorded_at: string;
  lines: {
    id: string;
    drug_name: string;
    batch_number: string;
    expiry_date: string;
    quantity: number;
  }[];
}

/** Transfers into or out of a store. */
export function listTransfers(accessToken: string, storeId: string) {
  return apiRequest<Paginated<StockTransfer>>(
    `/pharmacy/transfers/?store=${encodeURIComponent(storeId)}`,
    { accessToken },
  );
}

/** Move stock to another store, sent and received in one step. All lines or none. */
export function transferStock(
  accessToken: string,
  body: {
    from_store: string;
    to_store: string;
    transferred_on: string;
    note: string;
    client_request_id: string;
    /** Issuing a ward's request. */
    stock_request?: string;
    lines: { stock_item: string; quantity: number }[];
  },
) {
  return apiRequest<StockTransfer | Held>("/pharmacy/transfers/", {
    method: "POST",
    body,
    accessToken,
  });
}

export interface StockTakeLine {
  id: string;
  stock_item: string;
  drug_name: string;
  batch_number: string;
  expiry_date: string;
  /** Stock on hand when this batch was counted. */
  expected: number;
  counted: number;
  difference: number;
  note: string;
  counted_by_name: string;
  counted_at: string;
}

export interface StockTake {
  id: string;
  store: string;
  store_name: string;
  status: "OPEN" | "FINALISED" | "CANCELLED";
  status_label: string;
  note: string;
  started_by_name: string;
  started_at: string;
  closed_by_name: string;
  closed_at: string | null;
  cancel_reason: string;
  lines: StockTakeLine[];
  /** While counting: the batches to count, without quantities (a blind count). */
  to_count: { stock_item: string; drug_name: string; batch_number: string; expiry_date: string }[];
  /** Only on the finalise response. */
  result?: {
    corrected: number;
    unchanged: number;
    not_counted: { stock_item: string; drug_name: string; batch_number: string }[];
  };
}

export function listStockTakes(accessToken: string, storeId: string) {
  return apiRequest<Paginated<StockTake>>(
    `/pharmacy/stock-takes/?store=${encodeURIComponent(storeId)}`,
    { accessToken },
  );
}

/** Start a stock-take, or get the store's open one. */
export function startStockTake(accessToken: string, store: string) {
  return apiRequest<StockTake>("/pharmacy/stock-takes/start/", {
    method: "POST",
    body: { store },
    accessToken,
  });
}

/** Record (or replace) the count of one batch. */
export function countStockTakeBatch(
  accessToken: string,
  id: string,
  body: { stock_item: string; counted: number; note: string },
) {
  return apiRequest<StockTakeLine>(`/pharmacy/stock-takes/${id}/count/`, {
    method: "POST",
    body,
    accessToken,
  });
}

export function finaliseStockTake(accessToken: string, id: string) {
  return apiRequest<StockTake | Held>(`/pharmacy/stock-takes/${id}/finalise/`, {
    method: "POST",
    body: {},
    accessToken,
  });
}

export function cancelStockTake(accessToken: string, id: string, reason: string) {
  return apiRequest<StockTake>(`/pharmacy/stock-takes/${id}/cancel/`, {
    method: "POST",
    body: { reason },
    accessToken,
  });
}

export interface DispenseRecord {
  id: string;
  prescription_item: string;
  stock_item: string | null;
  quantity_dispensed: number;
  dispensed_at: string;
  dispensed_by_name: string;
  batch_number: string | null;
  reversed_at: string | null;
  reversal_reason: string;
  /** False when nothing on the bill covers this dispense (no tariff line). */
  charged?: boolean;
  /** The product handed over for an order naming an ingredient. */
  dispensed_drug_name?: string;
}

/** One press of Dispense. `requestId` is generated once per press, so a retry
 * after a dropped connection returns what was recorded instead of taking stock twice. */
export function dispenseMedication(
  accessToken: string,
  prescriptionItemId: string,
  storeId: string,
  quantity: number,
  requestId: string,
  allergyOverrideReason = "",
  product = "",
) {
  return apiRequest<DispenseRecord[]>("/pharmacy/dispense/", {
    method: "POST",
    body: {
      prescription_item: prescriptionItemId,
      store: storeId,
      quantity_dispensed: quantity,
      client_request_id: requestId,
      allergy_override_reason: allergyOverrideReason,
      ...(product ? { product } : {}),
    },
    accessToken,
  });
}

export interface DispenseProduct {
  id: string;
  name: string;
  kind: string;
  /** In-date units in the store asked about (null without a store). */
  on_hand: number | null;
}

/** What may be handed over against an order: the ordered medicine, or — for an
 * order naming an ingredient — the products recorded as containing only it. */
export function listDispenseProducts(
  accessToken: string,
  prescriptionItemId: string,
  storeId: string,
) {
  const query = new URLSearchParams({ prescription_item: prescriptionItemId, store: storeId });
  return apiRequest<{ ordered_as_ingredient: boolean; products: DispenseProduct[] }>(
    `/pharmacy/dispense/products/?${query}`,
    { accessToken },
  );
}

export function listOrderDispenses(accessToken: string, prescriptionItemId: string) {
  return apiRequest<{ results: DispenseRecord[] } | DispenseRecord[]>(
    `/pharmacy/dispense/?prescription_item=${encodeURIComponent(prescriptionItemId)}`,
    { accessToken },
  ).then((r) => (Array.isArray(r) ? r : r.results));
}

/** A dispense recorded in error, before the medicine left the pharmacy, goes back to its batch. */
export function reverseDispense(accessToken: string, id: string, reason: string) {
  return apiRequest<DispenseRecord>(`/pharmacy/dispense/${id}/reverse/`, {
    method: "POST",
    body: { reason },
    accessToken,
  });
}

/** apps/pharmacy/stock_alerts.py summary. Counts are null while a stock-take is open. */
export interface StockLevelRow {
  drug: string;
  drug_label: string;
  minimum: number;
  on_hand: number | null;
  low: boolean;
  set_by: string;
  set_at: string;
}

export interface ExpiryRow {
  id: string;
  drug_label: string;
  batch_number: string;
  expiry_date: string;
  quantity_on_hand: number | null;
  days_left: number;
}

export interface StockSummary {
  levels: StockLevelRow[];
  low: StockLevelRow[];
  expiring: ExpiryRow[];
  expired: ExpiryRow[];
  expiry_alert_days: number;
  counting: boolean;
}

export function getStockSummary(accessToken: string, storeId: string) {
  return apiRequest<StockSummary>(`/pharmacy/stores/${storeId}/levels/`, { accessToken });
}

/** Set (or change) a medicine's minimum level in a store. */
export function setStockLevel(
  accessToken: string,
  storeId: string,
  body: { drug: string; minimum: number },
) {
  return apiRequest<StockSummary>(`/pharmacy/stores/${storeId}/levels/`, {
    method: "POST",
    body,
    accessToken,
  });
}

// --- Controlled medicines (apps/pharmacy/controlled.py) ---

export interface ControlledMedicine {
  id: string;
  drug: string;
  drug_label: string;
  note: string;
  marked_by_name: string;
  marked_at: string;
}

export interface ControlledCheck {
  id: string;
  kind: string;
  kind_label: string;
  store: string;
  store_name: string;
  summary: string;
  status: "PENDING" | "CONFIRMED" | "DECLINED";
  status_label: string;
  requested_by: string | null;
  requested_by_name: string;
  requested_at: string;
  decided_by_name: string;
  decided_at: string | null;
  decline_reason: string;
  result_id: string;
}

/** A stock change with a controlled medicine on it: held (202) until a second person confirms. */
export interface Held {
  held: true;
  check: ControlledCheck;
}

export function isHeld(x: unknown): x is Held {
  return typeof x === "object" && x !== null && "held" in x;
}

export function listControlledMedicines(accessToken: string) {
  return apiRequest<ControlledMedicine[]>("/pharmacy/controlled-medicines/", { accessToken });
}

export function markControlled(accessToken: string, drug: string, note: string) {
  return apiRequest<ControlledMedicine>("/pharmacy/controlled-medicines/", {
    method: "POST",
    body: { drug, note },
    accessToken,
  });
}

export function unmarkControlled(accessToken: string, id: string, reason: string) {
  return apiRequest<void>(`/pharmacy/controlled-medicines/${id}/remove/`, {
    method: "POST",
    body: { reason },
    accessToken,
  });
}

export function listControlledChecks(accessToken: string, status?: string) {
  const q = status ? `?status=${status}` : "";
  return apiRequest<Paginated<ControlledCheck>>(`/pharmacy/controlled-checks/${q}`, {
    accessToken,
  });
}

export function confirmControlledCheck(accessToken: string, id: string) {
  return apiRequest<ControlledCheck>(`/pharmacy/controlled-checks/${id}/confirm/`, {
    method: "POST",
    body: {},
    accessToken,
  });
}

export function declineControlledCheck(accessToken: string, id: string, reason: string) {
  return apiRequest<ControlledCheck>(`/pharmacy/controlled-checks/${id}/decline/`, {
    method: "POST",
    body: { reason },
    accessToken,
  });
}

export interface RegisterRow {
  at: string | null;
  type: string;
  batch: string;
  quantity: number;
  balance: number;
  by: string;
  checked_by: string;
  client_id: string | null;
  client: string;
}

export function getControlledRegister(accessToken: string, store: string, drug: string) {
  return apiRequest<{ store: string; drug: string; rows: RegisterRow[]; on_hand: number }>(
    `/pharmacy/controlled-register/?store=${encodeURIComponent(store)}&drug=${encodeURIComponent(drug)}`,
    { accessToken },
  );
}

// --- Pack sizes and stock value (apps/pharmacy/valuation.py) ---

export interface MedicinePack {
  drug: string;
  drug_label: string;
  base_unit: string;
  base_unit_label: string;
  pack_size: number;
}

export interface MedicinePacks {
  packs: MedicinePack[];
  base_units: { value: string; label: string }[];
}

export function listMedicinePacks(accessToken: string) {
  return apiRequest<MedicinePacks>("/pharmacy/medicine-packs/", { accessToken });
}

export function setMedicinePack(
  accessToken: string,
  body: { drug: string; base_unit: string; pack_size: number },
) {
  return apiRequest<MedicinePacks>("/pharmacy/medicine-packs/", {
    method: "POST",
    body,
    accessToken,
  });
}

export interface StoreValue {
  rows: {
    id: string;
    drug_label: string;
    batch_number: string;
    expiry_date: string;
    quantity_on_hand: number;
    unit_cost: string | null;
    value: string | null;
  }[];
  total: string;
  uncosted: number;
  currency: string;
}

/** Finance staff and the Org Admin only (403 otherwise). */
export function getStoreValue(accessToken: string, storeId: string) {
  return apiRequest<StoreValue>(`/pharmacy/stores/${storeId}/value/`, { accessToken });
}

export interface StockRequest {
  id: string;
  requesting_store: string;
  requesting_store_name: string;
  supplying_store: string;
  supplying_store_name: string;
  note: string;
  status: "OPEN" | "PART_ISSUED" | "ISSUED" | "CANCELLED";
  status_label: string;
  requested_by_name: string;
  requested_at: string;
  cancelled_at: string | null;
  cancel_reason: string;
  lines: {
    id: string;
    drug: string;
    drug_label: string;
    quantity: number;
    issued: number;
    remaining: number;
  }[];
}

/** Ward stock requests at stores the user can open (apps/pharmacy/requests.py). */
export function listStockRequests(accessToken: string, status?: string) {
  const q = status ? `?status=${encodeURIComponent(status)}` : "";
  return apiRequest<Paginated<StockRequest>>(`/pharmacy/stock-requests/${q}`, { accessToken });
}

/** Ask a store for stock. Idempotent on `client_request_id`. */
export function createStockRequest(
  accessToken: string,
  body: {
    requesting_store: string;
    supplying_store: string;
    note: string;
    client_request_id: string;
    lines: { drug: string; quantity: number }[];
  },
) {
  return apiRequest<StockRequest>("/pharmacy/stock-requests/", {
    method: "POST",
    body,
    accessToken,
  });
}

export function cancelStockRequest(accessToken: string, id: string, reason: string) {
  return apiRequest<StockRequest>(`/pharmacy/stock-requests/${id}/cancel/`, {
    method: "POST",
    body: { reason },
    accessToken,
  });
}
