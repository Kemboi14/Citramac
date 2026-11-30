import { apiRequest } from "./apiClient";

/**
 * Payment clearance for medication and lab orders (apps/billing/gate.py,
 * order_payments.py). Ordering is never blocked; the pharmacy dispenses and
 * the lab collects once an order is cleared.
 */
export interface OrderClearance {
  cleared: boolean;
  /** INPATIENT, SHA, INSURER, EMPLOYER, WAIVER, PREAUTH, PAID, EMERGENCY;
   * not cleared: SELF_PAY (before any order), NOT_ON_BILL, AWAITING_PAYMENT. */
  basis: string;
  label: string;
  detail: string;
}

export type OrderKind = "medication" | "lab";

export interface AwaitingOrder {
  kind: OrderKind;
  id: string;
  client_id: string;
  client_name: string;
  client_number: string;
  what: string;
  /** Words to look the tariff line up by (the medicine's or test's name). */
  search_hint: string;
  ordered_at: string;
  ordered_by: string;
  on_bill: boolean;
  clearance: OrderClearance;
}

export function listOrdersAwaitingPayment(accessToken: string) {
  return apiRequest<{ orders: AwaitingOrder[] }>("/billing/orders-awaiting-payment/", {
    accessToken,
  });
}

/** The cashier puts the order on the client's bill (finance only). */
export function addOrderToBill(
  accessToken: string,
  kind: OrderKind,
  id: string,
  service: string,
  quantity: number,
) {
  return apiRequest<AwaitingOrder>(`/billing/orders/${kind}/${id}/add-to-bill/`, {
    method: "POST",
    body: { service, quantity },
    accessToken,
  });
}

/** A senior clinician's "emergency — give now, bill later", with the reason. */
export function recordEmergencyOverride(
  accessToken: string,
  kind: OrderKind,
  id: string,
  reason: string,
) {
  return apiRequest<AwaitingOrder>(`/billing/orders/${kind}/${id}/emergency/`, {
    method: "POST",
    body: { reason },
    accessToken,
  });
}
