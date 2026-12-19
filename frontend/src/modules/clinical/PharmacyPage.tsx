import { useEffect, useState } from "react";
import { useAuth } from "../../auth/useAuth";
import { usePatientContext } from "../../clinical/usePatientContext";
import { ApiError } from "../../lib/apiClient";
import { ORDER_STATUS_LABEL, type PrescribingState } from "../../lib/carePathwayApi";
import {
  dispenseMedication,
  listDispenseProducts,
  listOrderDispenses,
  listStores,
  reverseDispense,
  type DispenseProduct,
  type DispenseRecord,
  type Store,
} from "../../lib/pharmacyApi";
import { formatDateTime } from "../care/shared/format";
import { PrescribingModule } from "../care/record/modules/PrescribingModule";
import { PageHeader } from "../care/shared/ui";
import { OrderPaymentStatus } from "../care/shared/OrderPayment";
import { ClientPicker } from "../../clinical/ClientPicker";
import { ClientContext } from "../../clinical/ClientContext";

const FIELD_CLASS =
  "rounded-sm border border-surface-border bg-surface-card px-3 py-2 text-sm text-ink-900 outline-none transition-colors duration-150 focus:border-brand-green";
const LABEL_CLASS = "flex flex-col gap-1.5 text-sm font-medium text-ink-700";
const BUTTON_CLASS =
  "rounded-md bg-brand-green px-4 py-2 text-sm font-semibold text-on-primary shadow-sm hover:bg-brand-green-dark active:scale-[0.98] disabled:opacity-60 disabled:active:scale-100 transition-all duration-150";

/**
 * Prescribe, then dispense with FEFO batch selection. Orders are placed through
 * the same structured prescribing module as the client record (allergy lock and
 * hard stop, acknowledged warnings, coded route, prescriber and licence checks)
 * and land in the one MedicationRequest store; dispensing is against one of
 * those orders. Payment never blocks the order; it is checked here, when the
 * medicine is handed over (apps/billing/gate.py).
 */
export function PharmacyPage() {
  const { accessToken } = useAuth();
  const { selected } = usePatientContext();

  const [orders, setOrders] = useState<PrescribingState["orders"]>([]);
  const [orderId, setOrderId] = useState("");
  const [stores, setStores] = useState<Store[]>([]);
  const [storeId, setStoreId] = useState("");
  const [quantity, setQuantity] = useState(1);
  const [dispensed, setDispensed] = useState<DispenseRecord[] | null>(null);
  // The order's dispenses so far, newest first (reversible if recorded in error).
  const [history, setHistory] = useState<DispenseRecord[]>([]);
  // One id per press of Dispense, kept until it succeeds, so a retry after a
  // dropped connection is recognised and never takes stock twice.
  const [requestId, setRequestId] = useState(() => crypto.randomUUID());
  const [reversing, setReversing] = useState<string | null>(null);
  const [reverseReason, setReverseReason] = useState("");

  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  // An allergy recorded after the order was placed: the server asks for the
  // clinical reason before it dispenses.
  const [allergyPrompt, setAllergyPrompt] = useState<string | null>(null);
  const [allergyReason, setAllergyReason] = useState("");
  // An order naming an ingredient is filled with a product containing only it.
  const [products, setProducts] = useState<DispenseProduct[] | null>(null);
  const [productId, setProductId] = useState("");

  useEffect(() => {
    if (!accessToken) return;
    listStores(accessToken)
      .then((res) => {
        setStores(res.results);
        if (res.results.length > 0) setStoreId(res.results[0].id);
      })
      .catch(() => {
        /* store list is optional at page-load time */
      });
  }, [accessToken]);

  useEffect(() => {
    if (!accessToken || !orderId) return;
    listOrderDispenses(accessToken, orderId)
      .then(setHistory)
      .catch(() => {
        setHistory([]);
        setError(
          "Couldn't load what was already dispensed against this order. Check before dispensing again.",
        );
      });
  }, [accessToken, orderId, dispensed]);

  useEffect(() => {
    if (!accessToken || !orderId || !storeId) return;
    let live = true;
    listDispenseProducts(accessToken, orderId, storeId)
      .then((res) => {
        if (!live) return;
        setProducts(res.ordered_as_ingredient ? res.products : null);
        setProductId(
          res.ordered_as_ingredient && res.products.length === 1 ? res.products[0].id : "",
        );
      })
      .catch(() => {
        if (live) setProducts(null);
      });
    return () => {
      live = false;
    };
  }, [accessToken, orderId, storeId]);

  if (!selected) return <ClientPicker action="prescribe or dispense for" />;

  // Only an active order is dispensed; held, stopped and voided orders are listed
  // in the order table above with their reason.
  const active = orders.filter((o) => o.status === "active");
  const order = active.find((o) => o.id === orderId) ?? null;
  const payment = order?.payment;
  const blocked = payment ? !payment.cleared : false;
  const remaining =
    order && order.dispense_quantity !== null ? order.dispense_quantity - order.dispensed : null;
  const overQuantity = remaining !== null && quantity > remaining;

  const dispense = async () => {
    if (!accessToken || !order || !storeId) return;
    setError(null);
    setBusy(true);
    try {
      setDispensed(
        await dispenseMedication(
          accessToken,
          order.id,
          storeId,
          quantity,
          requestId,
          allergyReason,
          products ? productId : "",
        ),
      );
      setRequestId(crypto.randomUUID());
      setAllergyPrompt(null);
      setAllergyReason("");
    } catch (err) {
      const allergy = err instanceof ApiError ? err.fields?.allergy_override_reason : undefined;
      if (allergy) {
        setAllergyPrompt(String(Array.isArray(allergy) ? allergy[0] : allergy));
        return;
      }
      setError(
        err instanceof ApiError ? err.message : "Couldn't reach the server. Nothing was dispensed.",
      );
    } finally {
      setBusy(false);
    }
  };

  const reverse = async (id: string) => {
    if (!accessToken || reverseReason.trim().length < 5) return;
    setError(null);
    setBusy(true);
    try {
      await reverseDispense(accessToken, id, reverseReason.trim());
      setReversing(null);
      setReverseReason("");
      setHistory(await listOrderDispenses(accessToken, orderId));
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Couldn't reverse the dispense.");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="flex flex-col gap-6">
      <ClientContext />
      <PageHeader
        eyebrow="Pharmacy & medication"
        title={"Medication orders & review"}
        subtitle={selected.patientName}
      />

      <div className="rounded-lg border border-surface-border bg-surface-card p-6 shadow-sm">
        <h2 className="mb-4 font-display text-base font-semibold text-ink-900">1. Prescribe</h2>
        <PrescribingModule
          key={selected.patientId}
          patientId={selected.patientId}
          onOrdersChange={setOrders}
        />
      </div>

      <div className="rounded-lg border border-surface-border bg-surface-card p-6 shadow-sm">
        <h2 className="mb-4 font-display text-base font-semibold text-ink-900">2. Dispense</h2>
        {active.length === 0 ? (
          <p className="text-sm text-ink-500">No active medication orders for this client.</p>
        ) : (
          <div className="flex flex-wrap items-end gap-3">
            <label className={LABEL_CLASS}>
              Order
              <select
                className={FIELD_CLASS}
                value={orderId}
                onChange={(e) => {
                  setOrderId(e.target.value);
                  setDispensed(null);
                  setRequestId(crypto.randomUUID());
                  setAllergyPrompt(null);
                  setAllergyReason("");
                }}
              >
                <option value="">Choose an order…</option>
                {active.map((o) => (
                  <option key={o.id} value={o.id}>
                    {o.drug} — {o.dose}, {o.route}
                    {o.is_prn ? " PRN" : o.frequency ? `, ${o.frequency}` : ""}
                  </option>
                ))}
              </select>
            </label>
            <label className={LABEL_CLASS}>
              Store
              <select
                className={FIELD_CLASS}
                value={storeId}
                onChange={(e) => setStoreId(e.target.value)}
              >
                {stores.map((s) => (
                  <option key={s.id} value={s.id}>
                    {s.name}
                  </option>
                ))}
              </select>
            </label>
            {products && (
              <label className={LABEL_CLASS}>
                Product to hand over
                <select
                  className={FIELD_CLASS}
                  value={productId}
                  onChange={(e) => setProductId(e.target.value)}
                >
                  <option value="">
                    {products.length ? "Choose a product…" : "No product linked to this ingredient"}
                  </option>
                  {products.map((p) => (
                    <option key={p.id} value={p.id}>
                      {p.name}
                      {p.on_hand !== null ? ` — ${p.on_hand} in stock` : ""}
                    </option>
                  ))}
                </select>
              </label>
            )}
            <label className={LABEL_CLASS}>
              Quantity
              <input
                type="number"
                min={1}
                className={`${FIELD_CLASS} w-24`}
                value={quantity}
                onChange={(e) => setQuantity(Number(e.target.value))}
              />
            </label>
            <button
              type="button"
              disabled={
                busy ||
                !order ||
                !storeId ||
                (products !== null && !productId) ||
                blocked ||
                overQuantity ||
                quantity < 1 ||
                (allergyPrompt !== null && allergyReason.trim().length < 5)
              }
              className={BUTTON_CLASS}
              onClick={dispense}
            >
              Dispense
            </button>
          </div>
        )}
        {allergyPrompt && (
          <div className="mt-3" role="alert">
            <p className="text-sm font-semibold text-priority-red">{allergyPrompt}</p>
            <label className={LABEL_CLASS}>
              Reason for dispensing despite the allergy
              <input
                className={FIELD_CLASS}
                value={allergyReason}
                onChange={(e) => setAllergyReason(e.target.value)}
              />
            </label>
          </div>
        )}
        {remaining !== null && (
          <p className="mt-2 text-sm text-ink-700">
            Ordered {order?.dispense_quantity} in total · {order?.dispensed} dispensed ·{" "}
            <strong>{Math.max(remaining, 0)} remain</strong>
            {overQuantity && " — reduce the quantity."}
          </p>
        )}
        {orders.some((o) => o.status !== "active") && (
          <p className="mt-2 text-[12px] text-ink-500">
            Not shown, not to be dispensed:{" "}
            {orders
              .filter((o) => o.status !== "active")
              .map((o) => `${o.drug} ${o.dose} (${ORDER_STATUS_LABEL[o.status].toLowerCase()})`)
              .join(", ")}
            .
          </p>
        )}
        {payment && (
          <div className="mt-3 flex flex-col gap-1 text-sm">
            <span className="font-semibold text-ink-700">Payment for this order</span>
            <OrderPaymentStatus clearance={payment} />
            {blocked && (
              <span className="text-[12px] text-ink-500">
                A senior clinician can record an emergency override in the order list above.
              </span>
            )}
          </div>
        )}
        {dispensed && (
          <div className="mt-4 rounded-sm bg-brand-green-tint px-3 py-2 text-sm text-brand-green-dark">
            Dispensed {dispensed.reduce((sum, r) => sum + r.quantity_dispensed, 0)} unit(s) across{" "}
            {dispensed.length} batch(es) (earliest-expiring first).
            {dispensed.some((r) => r.charged === false) && (
              <span className="mt-1 block text-priority-red">
                Not charged: no tariff line is linked to this medicine. It is listed for finance
                under “not charged”.
              </span>
            )}
          </div>
        )}
        {order && history.length > 0 && (
          <div className="mt-4 flex flex-col gap-1.5 text-sm">
            <span className="font-semibold text-ink-700">Dispensed against this order</span>
            <ul className="flex flex-col gap-1.5">
              {history.map((r) => (
                <li key={r.id} className="flex flex-wrap items-center gap-2">
                  <span className={r.reversed_at ? "text-ink-500 line-through" : ""}>
                    {r.quantity_dispensed}
                    {r.dispensed_drug_name ? ` × ${r.dispensed_drug_name}` : ""} from batch{" "}
                    {r.batch_number ?? "—"} · {formatDateTime(r.dispensed_at)} ·{" "}
                    {r.dispensed_by_name}
                  </span>
                  {r.reversed_at ? (
                    <span className="text-[12px] text-ink-500">
                      Reversed {formatDateTime(r.reversed_at)} — {r.reversal_reason}
                    </span>
                  ) : reversing === r.id ? (
                    <span className="flex flex-wrap items-center gap-2">
                      <input
                        className={FIELD_CLASS}
                        aria-label="Why this dispense is reversed"
                        placeholder="Why (recorded in error, never handed over)"
                        value={reverseReason}
                        onChange={(e) => setReverseReason(e.target.value)}
                      />
                      <button
                        type="button"
                        className={BUTTON_CLASS}
                        disabled={busy || reverseReason.trim().length < 5}
                        onClick={() => void reverse(r.id)}
                      >
                        Reverse — back to stock
                      </button>
                      <button
                        type="button"
                        className="text-sm text-ink-500 underline"
                        onClick={() => setReversing(null)}
                      >
                        Cancel
                      </button>
                    </span>
                  ) : (
                    <button
                      type="button"
                      className="text-[12px] text-ink-500 underline"
                      onClick={() => {
                        setReversing(r.id);
                        setReverseReason("");
                      }}
                    >
                      Recorded in error?
                    </button>
                  )}
                </li>
              ))}
            </ul>
          </div>
        )}
      </div>

      {error && (
        <p className="rounded-sm bg-status-red-tint px-3 py-2 text-sm text-status-red">{error}</p>
      )}
    </div>
  );
}
