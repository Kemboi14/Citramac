import { AutoResizeTextarea } from "../../shared/AutoResizeTextarea";
import { useCallback, useEffect, useState } from "react";
import { useAuth } from "../../../../auth/useAuth";
import {
  changeOrderStatus,
  checkPrescribing,
  getPrescribing,
  placeOrder,
  cosignPrescription,
  type PrescribingCheck,
  type PrescribingState,
} from "../../../../lib/carePathwayApi";
import { DRUG_KIND_SHORT, searchDrugIndex, type DrugIndexEntry } from "../../../../lib/pharmacyApi";
import { EmergencyOverride, OrderPaymentStatus } from "../../shared/OrderPayment";
import { formatDate, formatDateTime } from "../../shared/format";
import {
  BTN,
  BTN_DANGER,
  BTN_GHOST,
  BTN_SM,
  FIELD_LABEL,
  INPUT,
  TABLE,
  TD,
  TH,
} from "../../shared/styles";
import { Callout, ErrorNote, Tag } from "../../shared/ui";
import { useValueSets } from "../../shared/useValueSets";
import { OrderStatusCell } from "./OrderStatusCell";
import { errorText } from "../../triage/helpers";

interface OrderForm {
  /** The dose as text — only when the unit is not in the served UCUM list. */
  dose: string;
  dose_value: string;
  /** A served UCUM code, or "" to write the dose as text. */
  dose_unit: string;
  route: string;
  frequency: string;
  is_prn: boolean;
  max: string;
  indication: string;
  controlled: boolean;
  order_type: "PRESCRIPTION" | "PRN" | "TELEPHONE";
  /** Telephone order: the prescriber who gave it. */
  authorised_by: string;
  /** Optional quantity to dispense in total (R4 dispenseRequest.quantity). */
  quantity: string;
  /** Optional course length in days; blank runs until stopped. */
  days: string;
  /** A depot (interval frequency): the date its first dose is due. */
  first_due: string;
}
const EMPTY: OrderForm = {
  dose: "",
  dose_value: "",
  dose_unit: "mg",
  route: "",
  frequency: "",
  is_prn: false,
  max: "",
  indication: "",
  controlled: false,
  order_type: "PRESCRIPTION",
  authorised_by: "",
  quantity: "",
  days: "",
  first_due: "",
};

type OrderRow = PrescribingState["orders"][number];

/** Structured medication orders. Checks run before the order exists: a recorded
 * allergy is a hard stop (cancel, or override with a reason — a junior's override
 * goes to a senior for co-signature), warnings must be acknowledged, and with
 * allergy status unknown prescribing is locked. Allergy and duplicate checks only —
 * no interaction, maximum-dose or QTc rules are applied (no licensed source). */
export function PrescribingModule({
  patientId,
  onOrdersChange,
  showOrders = true,
}: {
  patientId: string;
  /** False where the page lists the orders itself (the Psychiatry Medication tab). */
  showOrders?: boolean;
  /** Called with the order list whenever it is loaded or an order is placed. */
  onOrdersChange?: (orders: PrescribingState["orders"]) => void;
}) {
  const { accessToken } = useAuth();
  const vs = useValueSets();
  const [state, setPrescribingState] = useState<PrescribingState | null>(null);
  const setState = useCallback(
    (next: PrescribingState) => {
      setPrescribingState(next);
      onOrdersChange?.(next.orders);
    },
    [onOrdersChange],
  );
  const [error, setError] = useState<string | null>(null);
  // Kept until the order is placed, so a double click or a retry places it once.
  const [requestId, setRequestId] = useState(() => crypto.randomUUID());
  const [placing, setPlacing] = useState(false);
  // The order being confirmed, so a double click sends one co-sign, not two.
  const [confirmingId, setConfirmingId] = useState<string | null>(null);
  const [query, setQuery] = useState("");
  const [matches, setMatches] = useState<DrugIndexEntry[]>([]);
  const [drug, setDrug] = useState<DrugIndexEntry | null>(null);
  const [form, setForm] = useState<OrderForm>(EMPTY);
  const [checks, setChecks] = useState<PrescribingCheck | null>(null);
  const [ack, setAck] = useState(false);
  const [override, setOverride] = useState<string | null>(null);
  // "Change dose": the order the new one replaces (stopped when it is placed).
  const [replacing, setReplacing] = useState<OrderRow | null>(null);

  const load = useCallback(async () => {
    if (!accessToken) return;
    try {
      setState(await getPrescribing(accessToken, patientId));
    } catch (e) {
      setError(errorText(e, "Couldn't load prescribing."));
    }
  }, [accessToken, patientId, setState]);
  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- fetch on mount.
    void load();
  }, [load]);

  const resetChecks = () => {
    setChecks(null);
    setAck(false);
    setOverride(null);
  };
  const edit = (p: Partial<OrderForm>) => {
    setForm((f) => ({ ...f, ...p }));
    resetChecks();
  };

  async function search() {
    if (!accessToken || query.trim().length < 2) return;
    try {
      setMatches(await searchDrugIndex(accessToken, query.trim()));
    } catch (e) {
      setError(errorText(e, "Couldn't search the drug index."));
    }
  }

  // A PRN order is always as-needed (the server applies the same rule).
  const isPrn = form.is_prn || form.order_type === "PRN";
  const isDepot = !isPrn && !!state?.interval_frequencies.includes(form.frequency);
  const maxDays = state?.max_course_days ?? 365;
  const isStat = !isPrn && form.frequency === "Stat (once)";
  const days = Number(form.days);
  const missing = [
    form.order_type === "TELEPHONE" &&
      !form.authorised_by &&
      "the prescriber who gave the telephone order",
    !drug && "medicine",
    (form.dose_unit ? !(Number(form.dose_value) > 0) : !form.dose.trim()) && "dose",
    !form.route && "route",
    !isPrn && !form.frequency && "frequency (or mark PRN)",
    isPrn && !(Number(form.max) > 0) && "maximum PRN doses in 24 h",
    isPrn && !form.indication.trim() && "PRN indication",
    form.quantity.trim() !== "" &&
      !(Number.isInteger(Number(form.quantity)) && Number(form.quantity) > 0) &&
      "a whole-number quantity to dispense (or leave it blank)",
    !isStat &&
      form.days.trim() !== "" &&
      !(Number.isInteger(days) && days >= 1 && days <= maxDays) &&
      `a course length of 1 to ${maxDays} days (or leave it blank)`,
    isDepot && !form.first_due && "the date the first depot dose is due",
  ].filter(Boolean);

  async function runChecks() {
    if (!accessToken || !drug) return;
    setError(null);
    try {
      const result = await checkPrescribing(accessToken, patientId, drug.label, drug.code);
      setChecks(result);
      setAck(false);
      setOverride(result.blocking.length ? "" : null);
    } catch (e) {
      setError(errorText(e, "Couldn't run the check."));
    }
  }

  const markedControlled = !!drug && !!state?.controlled_drugs?.includes(drug.code);

  async function place() {
    if (!accessToken || !drug || placing) return;
    setError(null);
    setPlacing(true);
    try {
      setState(
        await placeOrder(accessToken, patientId, {
          client_request_id: requestId,
          drug: drug.code,
          ...(form.dose_unit
            ? { dose: "", dose_value: form.dose_value.trim(), dose_unit: form.dose_unit }
            : { dose: form.dose.trim() }),
          route: form.route,
          frequency: isPrn ? "" : form.frequency,
          is_prn: isPrn,
          prn_max_per_24h: isPrn ? Number(form.max) : undefined,
          indication: form.indication.trim(),
          controlled_drug: form.controlled,
          acknowledged_warnings: ack,
          override_reason: override ?? undefined,
          order_type: form.order_type,
          ...(form.order_type === "TELEPHONE" ? { authorised_by: form.authorised_by } : {}),
          ...(form.quantity.trim() ? { dispense_quantity: Number(form.quantity) } : {}),
          ...(!isStat && form.days.trim() ? { duration_days: days } : {}),
          ...(isDepot ? { first_due_on: form.first_due } : {}),
          ...(replacing ? { replaces: replacing.id } : {}),
        }),
      );
      setRequestId(crypto.randomUUID());
      setReplacing(null);
      setDrug(null);
      setQuery("");
      setMatches([]);
      setForm(EMPTY);
      resetChecks();
    } catch (e) {
      setError(errorText(e, "Couldn't place the order."));
    } finally {
      setPlacing(false);
    }
  }

  /** "Change dose": the old order stays as it is until the new one is placed. */
  function startReplace(o: OrderRow) {
    setReplacing(o);
    setDrug({
      code: o.drug_code,
      generic_name: o.drug,
      label: o.drug,
      kind: o.drug_kind,
      kind_label: "",
      form: "",
      strength: "",
    });
    setForm({
      ...EMPTY,
      route: "",
      frequency: o.is_prn ? "" : o.frequency,
      is_prn: o.is_prn,
      max: o.prn_max_per_24h ? String(o.prn_max_per_24h) : "",
      indication: o.indication,
      controlled: o.controlled_drug,
      // A depot's new order starts where the old one's next dose falls.
      first_due: o.next_due_on ?? "",
    });
    resetChecks();
  }

  async function cosign(id: string) {
    if (!accessToken || confirmingId) return;
    setConfirmingId(id);
    try {
      setState(await cosignPrescription(accessToken, id));
    } catch (e) {
      setError(errorText(e, "Couldn't confirm the order."));
    } finally {
      setConfirmingId(null);
    }
  }

  if (!state)
    return error ? (
      <ErrorNote>{error}</ErrorNote>
    ) : (
      <p className="text-[13px] text-ink-500">Loading…</p>
    );
  const hard = checks?.blocking ?? [];
  const warn = checks?.warnings ?? [];
  const canPlace =
    checks && (!warn.length || ack) && (!hard.length || (override ?? "").trim().length >= 5);
  return (
    <div className="flex flex-col gap-3">
      <ErrorNote>{error}</ErrorNote>
      {state.locked ? (
        <Callout tone="danger" role="alert">
          <strong>Prescribing locked — allergy status unknown.</strong> Record the allergy status in
          Intake (Allergies) first.
        </Callout>
      ) : (
        <div className="flex flex-wrap gap-2 text-[13px]">
          <Tag tone={state.allergy_status === "NONE" ? "brand" : "risk"}>{state.allergy_text}</Tag>
        </div>
      )}
      {!state.locked && (
        <div className="flex flex-col gap-2 rounded-lg border border-surface-border p-3">
          <div className={FIELD_LABEL}>New order — checks run before the order is placed</div>
          {replacing && (
            <Callout tone="warning">
              Replacing{" "}
              <strong>
                {replacing.drug} {replacing.dose}
              </strong>
              {replacing.is_prn ? " PRN" : ` ${replacing.frequency}`}. It is stopped when this order
              is placed, and stays as it is if you cancel.{" "}
              <button
                type="button"
                className={`${BTN_GHOST} ${BTN_SM}`}
                onClick={() => {
                  setReplacing(null);
                  setDrug(null);
                  setForm(EMPTY);
                  resetChecks();
                }}
              >
                Cancel change
              </button>
            </Callout>
          )}
          {state.payment && (
            <div className="flex flex-wrap items-center gap-2 text-[12.5px] text-ink-700">
              <span className="font-semibold">Payment:</span>
              <OrderPaymentStatus clearance={state.payment} />
            </div>
          )}
          {drug ? (
            <div className="flex flex-wrap items-center gap-2 text-[13px]">
              <strong>{drug.label}</strong>
              <span className="text-ink-500">{DRUG_KIND_SHORT[drug.kind]}</span>
              <button
                type="button"
                className={`${BTN_GHOST} ${BTN_SM}`}
                onClick={() => {
                  setDrug(null);
                  resetChecks();
                }}
              >
                Change
              </button>
              {drug.kind === "INGREDIENT" && (
                <p className="w-full text-[12.5px] text-ink-700">
                  Prescribed by ingredient: use this only when there is no national product for the
                  medicine, and write the strength and form in the dose.
                </p>
              )}
              {drug.kind === "LOCAL" && (
                <p className="w-full text-[12.5px] text-ink-700">
                  This is a local entry, not nationally coded. Search for the national product if
                  there is one.
                </p>
              )}
            </div>
          ) : (
            <div className="flex flex-wrap gap-2">
              <input
                className={`${INPUT} max-w-sm`}
                aria-label="Search medicine"
                placeholder="Search the national drug index"
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                onKeyDown={(e) => e.key === "Enter" && void search()}
              />
              <button
                type="button"
                className={`${BTN_GHOST} ${BTN_SM}`}
                disabled={query.trim().length < 2}
                onClick={() => void search()}
              >
                Search
              </button>
              {matches.length > 0 && (
                <select
                  className={`${INPUT} max-w-md`}
                  aria-label="Medicine"
                  value=""
                  onChange={(e) => {
                    setDrug(matches.find((m) => m.code === e.target.value) ?? null);
                    resetChecks();
                  }}
                >
                  <option value="">— choose the medicine —</option>
                  {matches.map((m) => (
                    <option key={m.code} value={m.code}>
                      {m.label} — {DRUG_KIND_SHORT[m.kind]}
                    </option>
                  ))}
                </select>
              )}
            </div>
          )}
          <div className="grid grid-cols-1 gap-2 sm:grid-cols-3">
            <div className="flex flex-col gap-2">
              <div className="flex gap-2">
                {form.dose_unit && (
                  <input
                    className={`${INPUT} !w-24`}
                    aria-label="Dose amount"
                    placeholder="Amount"
                    type="number"
                    min={0}
                    step="any"
                    value={form.dose_value}
                    onChange={(e) => edit({ dose_value: e.target.value })}
                  />
                )}
                <select
                  className={INPUT}
                  aria-label="Dose unit"
                  value={form.dose_unit}
                  onChange={(e) => edit({ dose_unit: e.target.value })}
                >
                  {(state?.dose_units ?? []).map((u) => (
                    <option key={u.code} value={u.code}>
                      {u.display}
                    </option>
                  ))}
                  <option value="">Other — write the dose</option>
                </select>
              </div>
              {!form.dose_unit && (
                <input
                  className={INPUT}
                  aria-label="Dose"
                  placeholder="Dose as prescribed, with its unit (e.g. 2 capsules)"
                  value={form.dose}
                  onChange={(e) => edit({ dose: e.target.value })}
                />
              )}
            </div>
            <select
              className={INPUT}
              aria-label="Route"
              value={form.route}
              onChange={(e) => edit({ route: e.target.value })}
            >
              <option value="">— route —</option>
              {vs.options("medication-route").map((o) => (
                <option key={o.code} value={o.code}>
                  {o.display}
                </option>
              ))}
            </select>
            {!isPrn && (
              <select
                className={INPUT}
                aria-label="Frequency"
                value={form.frequency}
                onChange={(e) => edit({ frequency: e.target.value })}
              >
                <option value="">— frequency —</option>
                {state.frequencies.map((f) => (
                  <option key={f}>{f}</option>
                ))}
              </select>
            )}
            <label className="flex flex-col gap-1 text-[13px]">
              <span>Order type</span>
              <select
                className={INPUT}
                aria-label="Order type"
                value={form.order_type}
                onChange={(e) =>
                  edit({ order_type: e.target.value as "PRESCRIPTION" | "PRN" | "TELEPHONE" })
                }
              >
                {vs.options("medication-order-type").map((o) => (
                  <option key={o.code} value={o.code}>
                    {o.display}
                  </option>
                ))}
              </select>
            </label>
            {form.order_type === "TELEPHONE" && (
              <label className="flex flex-col gap-1 text-[13px]">
                <span>Prescriber who gave the order</span>
                <select
                  className={INPUT}
                  aria-label="Prescriber who gave the order"
                  value={form.authorised_by}
                  onChange={(e) => edit({ authorised_by: e.target.value })}
                >
                  <option value="">— choose —</option>
                  {state.prescribers.map((p) => (
                    <option key={p.id} value={p.id}>
                      {p.name}
                    </option>
                  ))}
                </select>
              </label>
            )}
            <label className="flex items-center gap-2 text-[13px]">
              <input
                type="checkbox"
                checked={isPrn}
                disabled={form.order_type === "PRN"}
                onChange={(e) => edit({ is_prn: e.target.checked })}
              />{" "}
              PRN (as needed)
            </label>
            {isPrn && (
              <input
                className={INPUT}
                type="number"
                min={1}
                aria-label="Maximum doses in 24 hours"
                placeholder="Maximum doses in 24 h"
                value={form.max}
                onChange={(e) => edit({ max: e.target.value })}
              />
            )}
            <input
              className={INPUT}
              aria-label="Indication"
              placeholder={isPrn ? "PRN indication (required)" : "Indication"}
              value={form.indication}
              onChange={(e) => edit({ indication: e.target.value })}
            />
            <input
              className={INPUT}
              type="number"
              min={1}
              aria-label="Quantity to dispense (optional)"
              placeholder="Quantity to dispense (optional)"
              value={form.quantity}
              onChange={(e) => edit({ quantity: e.target.value })}
            />
            {!isStat && (
              <input
                className={INPUT}
                type="number"
                min={1}
                max={state.max_course_days}
                aria-label="Course length in days (optional)"
                placeholder="Course length, days (blank: until stopped)"
                value={form.days}
                onChange={(e) => edit({ days: e.target.value })}
              />
            )}
            {isDepot && (
              <label className="flex flex-col gap-1 text-[13px]">
                <span>First dose due</span>
                <input
                  className={INPUT}
                  type="date"
                  aria-label="First dose due"
                  value={form.first_due}
                  onChange={(e) => edit({ first_due: e.target.value })}
                />
              </label>
            )}
            <label className="flex items-center gap-2 text-[13px]">
              <input
                type="checkbox"
                checked={form.controlled || markedControlled}
                disabled={markedControlled}
                onChange={(e) => edit({ controlled: e.target.checked })}
              />{" "}
              Controlled drug (MAR asks for a witness)
              {markedControlled && " — marked controlled by the pharmacy"}
            </label>
          </div>
          {missing.length > 0 && (
            <p className="text-[11px] text-ink-500">Still needed: {missing.join(", ")}.</p>
          )}
          {!checks && (
            <button
              type="button"
              className={`${BTN} ${BTN_SM} self-start`}
              disabled={missing.length > 0}
              onClick={() => void runChecks()}
            >
              Check order
            </button>
          )}
          {checks && (
            <div className="flex flex-col gap-2">
              {hard.length > 0 && (
                <div className="rounded-lg border border-priority-red p-3">
                  <Callout tone="danger" role="alert">
                    <strong>Hard stop — allergy.</strong> {drug?.generic_name} should not be given:
                    <ul className="ml-4 list-disc">
                      {hard.map((m) => (
                        <li key={m}>{m}</li>
                      ))}
                    </ul>
                  </Callout>
                  <p className="mt-2 text-[12px] text-ink-500">
                    Cancelling is the safe default. Override only with a clear clinical reason; the
                    override is recorded
                    {state.is_senior ? "." : " and a senior clinician is asked to co-sign it."}
                  </p>
                  <AutoResizeTextarea
                    className="mt-2"
                    rows={2}
                    aria-label="Reason for overriding the allergy hard stop"
                    placeholder="Clinical reason for overriding"
                    value={override ?? ""}
                    onChange={(e) => setOverride(e.target.value)}
                  />
                  <button
                    type="button"
                    className={`${BTN_GHOST} ${BTN_SM} mt-2`}
                    onClick={() => {
                      setForm(EMPTY);
                      setDrug(null);
                      setQuery("");
                      setMatches([]);
                      resetChecks();
                    }}
                  >
                    Cancel order
                  </button>
                </div>
              )}
              {warn.length > 0 && (
                <div className="rounded-lg border border-priority-orange p-3">
                  <Callout tone="warning">
                    <strong>Review before placing this order</strong>
                    <ul className="ml-4 list-disc">
                      {warn.map((m) => (
                        <li key={m}>{m}</li>
                      ))}
                    </ul>
                  </Callout>
                  <label className="mt-2 flex items-center gap-2 text-[13px]">
                    <input
                      type="checkbox"
                      checked={ack}
                      onChange={(e) => setAck(e.target.checked)}
                    />{" "}
                    I have reviewed these warnings and the order is clinically appropriate
                  </label>
                </div>
              )}
              {!hard.length && !warn.length && (
                <Callout tone="success">No allergy match or duplicate found on the record.</Callout>
              )}
              {checks.not_checked.map((m) => (
                <Callout key={m}>{m}</Callout>
              ))}
              <button
                type="button"
                className={`${hard.length ? BTN_DANGER : BTN} ${BTN_SM} self-start`}
                disabled={!canPlace || placing}
                onClick={() => void place()}
              >
                {hard.length
                  ? "Override hard stop and place order"
                  : warn.length
                    ? "Place order with acknowledged warnings"
                    : "Place order"}
              </button>
            </div>
          )}
        </div>
      )}
      {showOrders && state.orders.length > 0 && (
        <div className="overflow-x-auto">
          <table className={TABLE}>
            <thead>
              <tr>
                <th className={TH}>Order</th>
                <th className={TH}>Status</th>
                <th className={TH}>Type</th>
                <th className={TH}>Checks</th>
                <th className={TH}>Payment</th>
                <th className={TH}>By</th>
              </tr>
            </thead>
            <tbody>
              {state.orders.map((o) => (
                <tr key={o.id}>
                  <td className={TD}>
                    {o.drug} {o.dose} {o.route}{" "}
                    {o.is_prn
                      ? `PRN (max ${o.prn_max_per_24h}/24 h) — ${o.indication}`
                      : o.frequency}
                    {o.controlled_drug && (
                      <>
                        {" "}
                        <Tag>CD</Tag>
                      </>
                    )}
                    {o.next_due_on && (
                      <span className="block text-[12px] text-ink-500">
                        Next dose due {formatDate(o.next_due_on)}
                      </span>
                    )}
                    {o.ends_at && (
                      <span className="block text-[12px] text-ink-500">
                        {o.status === "completed" ? "Course ended" : "Course ends"}{" "}
                        {formatDateTime(o.ends_at)} ({o.duration_days} days)
                      </span>
                    )}
                    {o.dispense_quantity !== null && (
                      <span className="block text-[12px] text-ink-500">
                        {o.dispensed} of {o.dispense_quantity} dispensed
                      </span>
                    )}
                  </td>
                  <td className={TD}>
                    <OrderStatusCell
                      order={o}
                      onChange={async (action, reason, note) => {
                        if (!accessToken) return;
                        setState(
                          await changeOrderStatus(accessToken, o.id, { action, reason, note }),
                        );
                      }}
                      onReplace={() => startReplace(o)}
                    />
                  </td>
                  <td className={TD}>
                    {vs.label("medication-order-type", o.order_type)}
                    {o.authorised_by && (
                      <span className="block text-[12px] text-ink-500">
                        Given by {o.authorised_by}
                      </span>
                    )}
                    {o.confirmation.state === "AWAITING" && (
                      <>
                        {" "}
                        <Tag tone="risk">awaiting confirmation — not to be given</Tag>
                        {o.can_confirm && (
                          <button
                            type="button"
                            className={`${BTN_GHOST} ${BTN_SM} ml-2`}
                            disabled={confirmingId !== null}
                            onClick={() => void cosign(o.id)}
                          >
                            Confirm
                          </button>
                        )}
                      </>
                    )}
                    {o.confirmation.state === "CONFIRMED" && (
                      <span className="block text-[12px] text-ink-500">
                        Confirmed by {o.cosigned_by}
                        {o.cosigned_at ? ` · ${formatDateTime(o.cosigned_at)}` : ""}
                      </span>
                    )}
                    {o.confirmation.state === "DECLINED" && (
                      <>
                        {" "}
                        <Tag tone="risk">declined — not to be given</Tag>
                        <span className="block text-[12px] text-ink-500">
                          {o.confirmation.reason}
                        </span>
                      </>
                    )}
                  </td>
                  <td className={TD}>
                    {o.allergy_override_reason && <Tag tone="risk">allergy override</Tag>}{" "}
                    {o.findings.length ? `${o.findings.length} finding(s) acknowledged` : "clear"}
                  </td>
                  <td className={TD}>
                    {o.payment && (
                      <div className="flex flex-col items-start gap-1.5">
                        <OrderPaymentStatus clearance={o.payment} compact />
                        {!o.payment.cleared && state.is_senior && (
                          <EmergencyOverride
                            kind="medication"
                            orderId={o.id}
                            onDone={() => void load()}
                          />
                        )}
                      </div>
                    )}
                  </td>
                  <td className={TD}>
                    {o.prescribed_by} · {formatDateTime(o.prescribed_at)}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
