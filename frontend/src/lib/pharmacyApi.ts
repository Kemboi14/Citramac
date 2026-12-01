import { apiRequest } from "./apiClient";

// Mirrors apps/pharmacy serializers — docs/07-CLINICAL-MODULES-SPEC.md §7.6.

/** National drug index: Kenya Core generic products and active ingredients
 * (apps.dha_interop, terminology/KENYA_CORE.md), plus older local entries. */
export interface DrugIndexEntry {
  code: string;
  /** Kenya Core display (a product's carries its strength and form). */
  generic_name: string;
  form: string;
  strength: string;
  /** Kenya Core CodeSystem URL; "" for a local entry. */
  code_system: string;
  kind: "PRODUCT" | "INGREDIENT" | "LOCAL";
}

export function searchDrugIndex(
  accessToken: string,
  query: string,
  kind?: "PRODUCT" | "INGREDIENT",
) {
  const params = new URLSearchParams({ q: query });
  if (kind) params.set("kind", kind);
  return apiRequest<DrugIndexEntry[]>(`/terminology/drug-index/search/?${params}`, {
    accessToken,
  });
}

export const DRUG_KIND_LABEL: Record<DrugIndexEntry["kind"], string> = {
  PRODUCT: "Product",
  INGREDIENT: "Ingredient",
  LOCAL: "Local",
};

export interface Store {
  id: string;
  name: string;
  store_type: string;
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
  batch_number: string;
  expiry_date: string;
  quantity_on_hand: number;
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
