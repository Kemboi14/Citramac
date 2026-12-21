import { useCallback, useEffect, useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { useAuth } from "../../../auth/useAuth";
import { listBillingServices, type BillingService } from "../../../lib/carePathwayApi";
import {
  addOrderToBill,
  listOrdersAwaitingPayment,
  type AwaitingOrder,
  type BillableKind,
  type NotChargedItem,
} from "../../../lib/orderPaymentApi";
import { formatDateTime } from "../shared/format";
import { OrderPaymentStatus } from "../shared/OrderPayment";
import { BTN, BTN_GHOST, BTN_SM, INPUT, TABLE, TD, TH } from "../shared/styles";
import { Card, ErrorNote } from "../shared/ui";
import { errorText } from "../triage/helpers";

/**
 * Medicines and lab tests ordered for self-pay clients that the pharmacy can't
 * dispense, or the lab can't collect, until they are paid (apps/billing/gate.py).
 * The cashier adds each to the client's bill (choosing its tariff line), then
 * takes payment in the client's billing workspace as for any other charge.
 */
export function OrdersAwaitingPayment() {
  const { accessToken, profile } = useAuth();
  const canBill = (profile?.permissions ?? []).includes("finance.manage");
  const [orders, setOrders] = useState<AwaitingOrder[] | null>(null);
  const [notCharged, setNotCharged] = useState<NotChargedItem[]>([]);
  const [services, setServices] = useState<BillingService[]>([]);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    if (!accessToken) return;
    try {
      const data = await listOrdersAwaitingPayment(accessToken);
      setOrders(data.orders);
      setNotCharged(data.not_charged);
    } catch (e) {
      setError(errorText(e, "Couldn't load the orders awaiting payment."));
    }
  }, [accessToken]);

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- fetch on mount.
    void load();
  }, [load]);

  useEffect(() => {
    if (!accessToken || !canBill) return;
    listBillingServices(accessToken)
      .then((all) => setServices(all.filter((s) => s.active && s.rate !== null)))
      .catch(() => {
        /* the add-to-bill picker shows its own empty state */
      });
  }, [accessToken, canBill]);

  if (orders === null && !error) return null;

  return (
    <Card title="Orders awaiting payment" bodyClassName="overflow-x-auto">
      <div className="flex flex-col gap-2">
        <p className="px-[18px] pt-3 text-[12.5px] text-ink-700">
          Self-pay medicines and tests that are dispensed or collected only once paid.{" "}
          {canBill
            ? "Add each to the client's bill, then take payment in the client's billing."
            : "Finance staff add them to the bill and take payment."}{" "}
          Inpatients, SHA, insurer, employer and waiver clients don&apos;t appear here.
        </p>
        <ErrorNote>{error}</ErrorNote>
        {orders && orders.length === 0 ? (
          <p className="px-[18px] pb-4 text-sm text-ink-700">Nothing is waiting for payment.</p>
        ) : (
          orders && (
            <div className="overflow-x-auto">
              <table className={TABLE}>
                <thead>
                  <tr>
                    <th className={TH}>Client</th>
                    <th className={TH}>Order</th>
                    <th className={TH}>Status</th>
                    <th className={TH}>
                      <span className="sr-only">Actions</span>
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {orders.map((o) => (
                    <tr key={`${o.kind}-${o.id}`}>
                      <td className={TD}>
                        {o.client_name}
                        <div className="text-[12px] text-ink-500">{o.client_number}</div>
                      </td>
                      <td className={TD}>
                        {o.kind === "medication" ? "Medicine" : "Lab test"}: {o.what}
                        <div className="text-[12px] text-ink-500">
                          {o.ordered_by || "—"} · {formatDateTime(o.ordered_at)}
                        </div>
                      </td>
                      <td className={TD}>
                        <OrderPaymentStatus clearance={o.clearance} compact />
                      </td>
                      <td className={TD}>
                        <div className="flex flex-col items-start gap-1.5">
                          {canBill && !o.on_bill && (
                            <AddToBill
                              item={{ ...o, quantity: 1 }}
                              services={services}
                              onAdded={() => void load()}
                            />
                          )}
                          <Link
                            className="text-[12.5px] font-semibold text-brand-green hover:underline"
                            to={`/clinical/clients/${o.client_id}/billing`}
                          >
                            {o.on_bill ? "Take payment" : "Open client billing"}
                          </Link>
                        </div>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )
        )}
        {notCharged.length > 0 && (
          <>
            <h3 className="px-[18px] pt-3 text-[13px] font-bold text-ink-900">
              Handed over, not charged
            </h3>
            <p className="px-[18px] text-[12.5px] text-ink-700">
              Dispensed or collected for clients who don&apos;t pay upfront, with no tariff line
              linked to the medicine or test. Add each to the bill; tick &ldquo;use this line next
              time&rdquo; and later ones are charged automatically.
            </p>
            <div className="overflow-x-auto">
              <table className={TABLE}>
                <thead>
                  <tr>
                    <th className={TH}>Client</th>
                    <th className={TH}>Handed over</th>
                    <th className={TH}>
                      <span className="sr-only">Actions</span>
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {notCharged.map((n) => (
                    <tr key={`${n.kind}-${n.id}`}>
                      <td className={TD}>
                        {n.client_name}
                        <div className="text-[12px] text-ink-500">{n.client_number}</div>
                      </td>
                      <td className={TD}>
                        {n.kind === "dispense" ? "Medicine" : "Lab test"}: {n.what}
                        <div className="text-[12px] text-ink-500">
                          {n.handed_over_by || "—"} · {formatDateTime(n.handed_over_at)}
                        </div>
                      </td>
                      <td className={TD}>
                        {canBill ? (
                          <AddToBill item={n} services={services} onAdded={() => void load()} />
                        ) : (
                          <span className="text-[12.5px] text-ink-500">For finance staff</span>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </>
        )}
      </div>
    </Card>
  );
}

interface BillableItem {
  kind: BillableKind;
  id: string;
  what: string;
  search_hint: string;
  quantity: number;
  linked_service: string;
}

function AddToBill({
  item,
  services,
  onAdded,
}: {
  item: BillableItem;
  services: BillingService[];
  onAdded: () => void;
}) {
  const { accessToken } = useAuth();
  const order = item;
  const linked = services.find((s) => s.id === item.linked_service);
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState(linked ? "" : item.search_hint);
  const [serviceId, setServiceId] = useState(linked?.id ?? "");
  const [quantity, setQuantity] = useState(String(item.quantity || 1));
  const [remember, setRemember] = useState(!linked);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const matches = useMemo(() => {
    const words = query.toLowerCase().split(/\s+/).filter(Boolean);
    return services
      .filter((s) => {
        const text =
          `${s.display_name || s.name} ${s.medicine_name} ${s.mass} ${s.category}`.toLowerCase();
        return words.every((w) => text.includes(w));
      })
      .slice(0, 30);
  }, [query, services]);

  if (!open)
    return (
      <button type="button" className={`${BTN} ${BTN_SM}`} onClick={() => setOpen(true)}>
        Add to bill
      </button>
    );

  async function save() {
    if (!accessToken) return;
    setBusy(true);
    setError(null);
    try {
      await addOrderToBill(
        accessToken,
        order.kind,
        order.id,
        serviceId,
        Number(quantity),
        remember && serviceId !== item.linked_service,
      );
      setOpen(false);
      onAdded();
    } catch (e) {
      setError(errorText(e, "Couldn't add it to the bill."));
    } finally {
      setBusy(false);
    }
  }

  const quantityOk = Number.isInteger(Number(quantity)) && Number(quantity) >= 1;

  return (
    <div className="flex min-w-72 flex-col gap-1.5">
      <input
        className={INPUT}
        aria-label={`Search the tariff for ${order.what}`}
        placeholder="Search the tariff"
        value={query}
        onChange={(e) => {
          setQuery(e.target.value);
          setServiceId("");
        }}
      />
      <select
        className={INPUT}
        aria-label="Tariff line"
        value={serviceId}
        onChange={(e) => setServiceId(e.target.value)}
      >
        <option value="">
          {matches.length ? "Choose the tariff line…" : "No priced tariff line matches"}
        </option>
        {matches.map((s) => (
          <option key={s.id} value={s.id}>
            {s.display_name || s.name} — KES {s.rate}
          </option>
        ))}
      </select>
      <label className="flex items-center gap-2 text-[12.5px] text-ink-700">
        Quantity
        <input
          type="number"
          min={1}
          step={1}
          className={`${INPUT} w-20`}
          value={quantity}
          onChange={(e) => setQuantity(e.target.value)}
        />
      </label>
      <label className="flex items-center gap-2 text-[12.5px] text-ink-700">
        <input type="checkbox" checked={remember} onChange={(e) => setRemember(e.target.checked)} />
        Use this line for {item.search_hint} next time
      </label>
      <ErrorNote>{error}</ErrorNote>
      <div className="flex gap-1.5">
        <button
          type="button"
          className={`${BTN} ${BTN_SM}`}
          disabled={busy || !serviceId || !quantityOk}
          onClick={() => void save()}
        >
          Add to bill
        </button>
        <button type="button" className={`${BTN_GHOST} ${BTN_SM}`} onClick={() => setOpen(false)}>
          Cancel
        </button>
      </div>
      <span className="text-[11.5px] text-ink-500">
        Priced at the client&apos;s rate (insurer rate when one applies).
      </span>
    </div>
  );
}
