import { apiRequest } from "./apiClient";

// Mirrors apps/pharmacy serializers — docs/07-CLINICAL-MODULES-SPEC.md §7.6.

export interface DrugIndexEntry {
  code: string;
  generic_name: string;
  form: string;
  strength: string;
}

export function searchDrugIndex(accessToken: string, query: string) {
  return apiRequest<DrugIndexEntry[]>(
    `/terminology/drug-index/search/?q=${encodeURIComponent(query)}`,
    { accessToken },
  );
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
    drug: string;
    drug_name: string;
    batch_number: string;
    expiry_date: string;
    quantity: number;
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
  return apiRequest<StockReceipt>("/pharmacy/receipts/", { method: "POST", body, accessToken });
}

export interface DispenseRecord {
  id: string;
  prescription_item: string;
  stock_item: string | null;
  quantity_dispensed: number;
}

export function dispenseMedication(
  accessToken: string,
  prescriptionItemId: string,
  storeId: string,
  quantity: number,
) {
  return apiRequest<DispenseRecord[]>("/pharmacy/dispense/", {
    method: "POST",
    body: {
      prescription_item: prescriptionItemId,
      store: storeId,
      quantity_dispensed: quantity,
    },
    accessToken,
  });
}
