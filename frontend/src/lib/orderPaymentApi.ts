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
/** What the cashier can put on a bill: an order before hand-over, or a dispense / sample after. */
export type BillableKind = OrderKind | "dispense";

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
  /** The tariff line linked to this medicine or test ("" when none). */
  linked_service: string;
}

/** A medicine dispensed or a sample collected with no charge (no tariff line was linked). */
export interface NotChargedItem {
  kind: "dispense" | "lab";
  id: string;
  client_id: string;
  client_name: string;
  client_number: string;
  what: string;
  search_hint: string;
  quantity: number;
  linked_service: string;
  handed_over_at: string;
  handed_over_by: string;
}

export function listOrdersAwaitingPayment(accessToken: string) {
  return apiRequest<{ orders: AwaitingOrder[]; not_charged: NotChargedItem[] }>(
    "/billing/orders-awaiting-payment/",
    {
      accessToken,
    },
  );
}

/** The cashier puts it on the client's bill (finance only). `remember` links the
 * line to the medicine or test, so later hand-overs are charged at it automatically. */
export function addOrderToBill(
  accessToken: string,
  kind: BillableKind,
  id: string,
  service: string,
  quantity: number,
  remember = false,
) {
  return apiRequest<unknown>(`/billing/orders/${kind}/${id}/add-to-bill/`, {
    method: "POST",
    body: { service, quantity, remember },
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
