import { useMemo, useState } from "react";
import { useAuth } from "../../auth/useAuth";
import {
  ADJUSTMENT_REASONS,
  RETURN_REASONS,
  adjustStock,
  returnToSupplier,
  transferStock,
  type StockAdjustment,
  type StockItem,
  type StockReceipt,
  type StockTransfer,
  type Store,
  type SupplierReturn,
  isHeld,
  type Held,
} from "../../lib/pharmacyApi";
import { formatDate, formatDateTime, newRequestId } from "../care/shared/format";
import { BTN, BTN_GHOST, BTN_SM, INPUT, TABLE, TD, TH } from "../care/shared/styles";
import { Callout, Card, ErrorNote, Field } from "../care/shared/ui";
import { errorText } from "../care/triage/helpers";
import { HeldCallout } from "./PharmacyControlledPage";
import { daysUntil, todayLocal } from "./pharmacyDates";

/**
 * Correcting stock after it was received: an adjustment to one batch (with its
 * reason) and a return of one or more batches to a supplier. Both are
 * append-only movements on the stock ledger; a wrong one is undone by another
 * adjustment, never edited. Inventory, not patient data.
 */

function isWholeAboveZero(value: string) {
  const n = Number(value);
  return value.trim() !== "" && Number.isInteger(n) && n > 0;
}

export function AdjustBatchForm({
  batch,
  receipts,
  onDone,
  onCancel,
}: {
  batch: StockItem;
  receipts: StockReceipt[];
  onDone: (adjustment: StockAdjustment | Held) => void;
  onCancel: () => void;
}) {
  const { accessToken } = useAuth();
  const expired = daysUntil(batch.expiry_date) < 0;
  const reasons = ADJUSTMENT_REASONS.filter((r) => r.value !== "EXPIRED_DESTROYED" || expired);
  const [reason, setReason] = useState("COUNT_CORRECTION");
  const [direction, setDirection] = useState<"remove" | "add">("remove");
  const [quantity, setQuantity] = useState("");
  const [note, setNote] = useState("");
  const [receipt, setReceipt] = useState("");
  // One id per adjustment being entered, so a retry is recorded once.
  const [requestId] = useState(newRequestId);
  const [confirming, setConfirming] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const twoWay = ADJUSTMENT_REASONS.find((r) => r.value === reason)?.twoWay ?? false;
  const adding = twoWay && direction === "add";
  const deliveries = receipts.filter((r) => r.lines.some((l) => l.stock_item === batch.id));
  const signed = (adding ? 1 : -1) * Number(quantity);

  const missing: string[] = [];
  if (!isWholeAboveZero(quantity)) missing.push("quantity (a whole number above 0)");
  else if (!adding && Number(quantity) > batch.quantity_on_hand)
    missing.push(`a quantity no more than the ${batch.quantity_on_hand} on hand`);
  if (!note.trim()) missing.push("what happened");
  if (reason === "RECEIPT_ERROR" && !receipt) missing.push("the delivery entered wrongly");

  async function submit() {
    if (!accessToken) return;
    setBusy(true);
    setError(null);
    try {
      const saved = await adjustStock(accessToken, {
        stock_item: batch.id,
        reason,
        quantity: signed,
        note: note.trim(),
        receipt: reason === "RECEIPT_ERROR" ? receipt : null,
        client_request_id: requestId,
      });
      onDone(saved);
    } catch (e) {
      setConfirming(false);
      setError(errorText(e, "Couldn't reach the server. Nothing was lost — try again."));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Card title={`Adjust ${batch.drug_label}, batch ${batch.batch_number}`}>
      <div className="flex flex-col gap-4">
        <p className="text-[13px] text-ink-700">
          {batch.quantity_on_hand} on hand, expiry {formatDate(batch.expiry_date)}. An adjustment
          can&apos;t be edited; a wrong one is undone by another adjustment.
        </p>
        <div className="grid gap-3 sm:grid-cols-3">
          <Field label="Reason" htmlFor="adj-reason">
            <select
              id="adj-reason"
              className={INPUT}
              value={reason}
              onChange={(e) => {
                setReason(e.target.value);
                setDirection("remove");
                setConfirming(false);
              }}
            >
              {reasons.map((r) => (
                <option key={r.value} value={r.value}>
                  {r.label}
                </option>
              ))}
            </select>
          </Field>
          {twoWay ? (
            <Field label="Change" htmlFor="adj-direction">
              <select
                id="adj-direction"
                className={INPUT}
                value={direction}
                onChange={(e) => setDirection(e.target.value as "remove" | "add")}
              >
                <option value="remove">Take away from stock</option>
                <option value="add">Add to stock</option>
              </select>
            </Field>
          ) : (
            <Field label="Change" htmlFor="adj-direction">
              <input id="adj-direction" className={INPUT} value="Take away from stock" disabled />
            </Field>
          )}
          <Field label="Quantity (units)" htmlFor="adj-qty">
            <input
              id="adj-qty"
              type="number"
              min={1}
              step={1}
              inputMode="numeric"
              className={INPUT}
              value={quantity}
              onChange={(e) => setQuantity(e.target.value)}
            />
          </Field>
        </div>
        {reason === "RECEIPT_ERROR" &&
          (deliveries.length === 0 ? (
            <Callout tone="warning">
              None of this store&apos;s recent deliveries brought in this batch. Use a stock count
              correction instead.
            </Callout>
          ) : (
            <Field label="Delivery entered wrongly" htmlFor="adj-receipt">
              <select
                id="adj-receipt"
                className={INPUT}
                value={receipt}
                onChange={(e) => setReceipt(e.target.value)}
              >
                <option value="">Choose…</option>
                {deliveries.map((r) => (
                  <option key={r.id} value={r.id}>
                    {r.supplier} {r.reference} — {formatDate(r.received_on)}
                  </option>
                ))}
              </select>
            </Field>
          ))}
        <Field label="What happened" htmlFor="adj-note">
          <textarea
            spellCheck
            autoCorrect="on"
            id="adj-note"
            className={INPUT}
            rows={2}
            maxLength={2000}
            value={note}
            onChange={(e) => setNote(e.target.value)}
          />
        </Field>
        <ErrorNote>{error}</ErrorNote>
        {missing.length > 0 && (
          <p className="text-[12.5px] text-ink-700">Still needed: {missing.join("; ")}.</p>
        )}
        {confirming ? (
          <Callout tone="warning" label="Confirm">
            <p>
              {adding ? "Add" : "Take away"} {Number(quantity)} unit(s) {adding ? "to" : "from"}{" "}
              batch {batch.batch_number}, leaving {batch.quantity_on_hand + signed} on hand?
            </p>
            <div className="mt-2 flex gap-2">
              <button type="button" className={BTN} disabled={busy} onClick={() => void submit()}>
                {busy ? "Saving…" : "Yes, adjust"}
              </button>
              <button
                type="button"
                className={BTN_GHOST}
                disabled={busy}
                onClick={() => setConfirming(false)}
              >
                Back
              </button>
            </div>
          </Callout>
        ) : (
          <div className="flex gap-2">
            <button
              type="button"
              className={BTN}
              disabled={missing.length > 0}
              onClick={() => setConfirming(true)}
            >
              Adjust
            </button>
            <button type="button" className={BTN_GHOST} onClick={onCancel}>
              Cancel
            </button>
          </div>
        )}
      </div>
    </Card>
  );
}

interface ReturnLineDraft {
  key: string;
  stock_item: string;
  quantity: string;
}

function emptyReturnLine(): ReturnLineDraft {
  return { key: newRequestId(), stock_item: "", quantity: "" };
}

export function ReturnToSupplierForm({
  store,
  stock,
  receipts,
  onReturned,
}: {
  store: Store;
  stock: StockItem[];
  receipts: StockReceipt[];
  onReturned: () => void;
}) {
  const { accessToken } = useAuth();
  const [open, setOpen] = useState(false);
  const [supplier, setSupplier] = useState("");
  const [reference, setReference] = useState("");
  const [returnedOn, setReturnedOn] = useState(todayLocal);
  const [reason, setReason] = useState("EXPIRED");
  const [receipt, setReceipt] = useState("");
  const [note, setNote] = useState("");
  const [lines, setLines] = useState<ReturnLineDraft[]>(() => [emptyReturnLine()]);
  const [requestId, setRequestId] = useState(newRequestId);
  const [confirming, setConfirming] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState<SupplierReturn | null>(null);
  const [held, setHeld] = useState<Held | null>(null);

  const available = stock.filter((b) => b.quantity_on_hand > 0);
  const byId = useMemo(() => new Map(stock.map((b) => [b.id, b])), [stock]);
  const today = todayLocal();

  const updateLine = (key: string, patch: Partial<ReturnLineDraft>) =>
    setLines((current) => current.map((l) => (l.key === key ? { ...l, ...patch } : l)));

  const missing: string[] = [];
  if (!supplier.trim()) missing.push("supplier");
  if (!reference.trim()) missing.push("return or credit note number");
  if (!returnedOn) missing.push("date returned");
  else if (returnedOn > today) missing.push("a date returned that is not in the future");
  if (reason === "OTHER" && !note.trim()) missing.push("why the stock is going back");
  const chosen = new Set<string>();
  lines.forEach((l, i) => {
    const n = i + 1;
    const batch = byId.get(l.stock_item);
    if (!batch) missing.push(`line ${n}: batch`);
    else if (chosen.has(batch.id)) missing.push(`line ${n}: a batch not on another line`);
    if (batch) chosen.add(batch.id);
    if (!isWholeAboveZero(l.quantity)) missing.push(`line ${n}: quantity (a whole number above 0)`);
    else if (batch && Number(l.quantity) > batch.quantity_on_hand)
      missing.push(`line ${n}: no more than the ${batch.quantity_on_hand} on hand`);
  });

  function reset() {
    setSupplier("");
    setReference("");
    setReturnedOn(todayLocal());
    setReason("EXPIRED");
    setReceipt("");
    setNote("");
    setLines([emptyReturnLine()]);
    setRequestId(newRequestId());
    setConfirming(false);
  }

  async function submit() {
    if (!accessToken) return;
    setBusy(true);
    setError(null);
    try {
      const saved = await returnToSupplier(accessToken, {
        store: store.id,
        supplier: supplier.trim(),
        reference: reference.trim(),
        returned_on: returnedOn,
        reason,
        note: note.trim(),
        receipt: receipt || null,
        client_request_id: requestId,
        lines: lines.map((l) => ({ stock_item: l.stock_item, quantity: Number(l.quantity) })),
      });
      setHeld(isHeld(saved) ? saved : null);
      setDone(isHeld(saved) ? null : saved);
      reset();
      setOpen(false);
      onReturned();
    } catch (e) {
      setConfirming(false);
      setError(errorText(e, "Couldn't reach the server. Nothing was lost — try again."));
    } finally {
      setBusy(false);
    }
  }

  if (!open) {
    return (
      <div className="flex flex-col gap-3">
        {held && <HeldCallout held={held} />}
        {done && (
          <Callout tone="success" role="status">
            Returned {done.lines.reduce((sum, l) => sum + l.quantity, 0)} unit(s) on{" "}
            {done.lines.length} line(s) to {done.supplier} ({done.reference}) from {done.store_name}
            .
          </Callout>
        )}
        <div>
          <button
            type="button"
            className={BTN_GHOST}
            disabled={available.length === 0}
            onClick={() => {
              setDone(null);
              setOpen(true);
            }}
          >
            Return to supplier
          </button>
        </div>
      </div>
    );
  }

  const totalUnits = lines.reduce((sum, l) => sum + (Number(l.quantity) || 0), 0);

  return (
    <Card title={`Return stock from ${store.name} to a supplier`}>
      <div className="flex flex-col gap-4">
        <div className="grid gap-3 sm:grid-cols-3">
          <Field label="Supplier" htmlFor="ret-supplier">
            <input
              id="ret-supplier"
              className={INPUT}
              value={supplier}
              maxLength={200}
              onChange={(e) => setSupplier(e.target.value)}
            />
          </Field>
          <Field label="Return / credit note no." htmlFor="ret-reference">
            <input
              id="ret-reference"
              className={INPUT}
              value={reference}
              maxLength={100}
              onChange={(e) => setReference(e.target.value)}
            />
          </Field>
          <Field label="Date returned" htmlFor="ret-date">
            <input
              id="ret-date"
              type="date"
              className={INPUT}
              value={returnedOn}
              max={today}
              onChange={(e) => setReturnedOn(e.target.value)}
            />
          </Field>
          <Field label="Reason" htmlFor="ret-reason">
            <select
              id="ret-reason"
              className={INPUT}
              value={reason}
              onChange={(e) => setReason(e.target.value)}
            >
              {RETURN_REASONS.map((r) => (
                <option key={r.value} value={r.value}>
                  {r.label}
                </option>
              ))}
            </select>
          </Field>
          <Field label="Delivery it came with (optional)" htmlFor="ret-receipt">
            <select
              id="ret-receipt"
              className={INPUT}
              value={receipt}
              onChange={(e) => setReceipt(e.target.value)}
            >
              <option value="">Not known / not listed</option>
              {receipts.map((r) => (
                <option key={r.id} value={r.id}>
                  {r.supplier} {r.reference} — {formatDate(r.received_on)}
                </option>
              ))}
            </select>
          </Field>
        </div>

        <div className="flex flex-col gap-3">
          {lines.map((line, i) => {
            const batch = byId.get(line.stock_item);
            return (
              <div
                key={line.key}
                className="flex flex-col gap-3 rounded-lg border border-surface-border p-3"
              >
                <div className="flex items-center justify-between text-xs font-semibold uppercase tracking-wide text-ink-700">
                  Line {i + 1}
                  {lines.length > 1 && (
                    <button
                      type="button"
                      className={`${BTN_GHOST} ${BTN_SM}`}
                      onClick={() => setLines((c) => c.filter((l) => l.key !== line.key))}
                    >
                      Remove
                    </button>
                  )}
                </div>
                <div className="grid gap-3 sm:grid-cols-3">
                  <Field label="Batch" htmlFor={`ret-batch-${line.key}`} className="sm:col-span-2">
                    <select
                      id={`ret-batch-${line.key}`}
                      className={INPUT}
                      value={line.stock_item}
                      onChange={(e) => updateLine(line.key, { stock_item: e.target.value })}
                    >
                      <option value="">Choose…</option>
                      {available.map((b) => (
                        <option key={b.id} value={b.id}>
                          {b.drug_label} — batch {b.batch_number}, exp {formatDate(b.expiry_date)},{" "}
                          {b.quantity_on_hand} on hand
                        </option>
                      ))}
                    </select>
                  </Field>
                  <Field label="Quantity (units)" htmlFor={`ret-qty-${line.key}`}>
                    <input
                      id={`ret-qty-${line.key}`}
                      type="number"
                      min={1}
                      max={batch?.quantity_on_hand}
                      step={1}
                      inputMode="numeric"
                      className={INPUT}
                      value={line.quantity}
                      onChange={(e) => updateLine(line.key, { quantity: e.target.value })}
                    />
                  </Field>
                </div>
              </div>
            );
          })}
          <div>
            <button
              type="button"
              className={`${BTN_GHOST} ${BTN_SM}`}
              disabled={lines.length >= 100}
              onClick={() => setLines((c) => [...c, emptyReturnLine()])}
            >
              Add a line
            </button>
          </div>
        </div>

        <Field
          label={reason === "OTHER" ? "Why it is going back" : "Note (optional)"}
          htmlFor="ret-note"
        >
          <textarea
            spellCheck
            autoCorrect="on"
            id="ret-note"
            className={INPUT}
            rows={2}
            maxLength={2000}
            value={note}
            onChange={(e) => setNote(e.target.value)}
          />
        </Field>

        <ErrorNote>{error}</ErrorNote>
        {missing.length > 0 && (
          <p className="text-[12.5px] text-ink-700">Still needed: {missing.join("; ")}.</p>
        )}

        {confirming ? (
          <Callout tone="warning" label="Confirm">
            <p>
              Return {totalUnits} unit(s) on {lines.length} line(s) from {store.name} to{" "}
              {supplier.trim()} ({reference.trim()})? A return can&apos;t be edited once recorded.
            </p>
            <div className="mt-2 flex gap-2">
              <button type="button" className={BTN} disabled={busy} onClick={() => void submit()}>
                {busy ? "Recording…" : "Yes, return"}
              </button>
              <button
                type="button"
                className={BTN_GHOST}
                disabled={busy}
                onClick={() => setConfirming(false)}
              >
                Back
              </button>
            </div>
          </Callout>
        ) : (
          <div className="flex gap-2">
            <button
              type="button"
              className={BTN}
              disabled={missing.length > 0}
              onClick={() => setConfirming(true)}
            >
              Return
            </button>
            <button
              type="button"
              className={BTN_GHOST}
              onClick={() => {
                reset();
                setError(null);
                setOpen(false);
              }}
            >
              Cancel
            </button>
          </div>
        )}
      </div>
    </Card>
  );
}

export function AdjustmentsCard({ adjustments }: { adjustments: StockAdjustment[] }) {
  return (
    <Card title="Recent adjustments" bodyClassName="overflow-x-auto">
      {adjustments.length === 0 ? (
        <p className="p-[18px] text-sm text-ink-700">No adjustments in this store.</p>
      ) : (
        <table className={TABLE}>
          <thead>
            <tr>
              <th className={TH}>When</th>
              <th className={TH}>Batch</th>
              <th className={TH}>Reason</th>
              <th className={`${TH} text-right`}>Change</th>
              <th className={TH}>By</th>
            </tr>
          </thead>
          <tbody>
            {adjustments.map((a) => (
              <tr key={a.id}>
                <td className={TD}>{formatDateTime(a.recorded_at)}</td>
                <td className={TD}>
                  {a.drug_name}
                  <div className="text-[12px] text-ink-500">
                    batch {a.batch_number}, exp {formatDate(a.expiry_date)}
                  </div>
                </td>
                <td className={TD}>
                  {a.reason_label}
                  {a.receipt_reference && (
                    <span className="text-ink-500"> ({a.receipt_reference})</span>
                  )}
                  <div className="text-[12px] text-ink-700">{a.note}</div>
                </td>
                <td className={`${TD} text-right tabular-nums`}>
                  {a.quantity > 0 ? `+${a.quantity}` : a.quantity}
                </td>
                <td className={TD}>{a.recorded_by_name || "—"}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </Card>
  );
}

export function ReturnsCard({ returns }: { returns: SupplierReturn[] }) {
  return (
    <Card title="Returns to suppliers" bodyClassName="overflow-x-auto">
      {returns.length === 0 ? (
        <p className="p-[18px] text-sm text-ink-700">Nothing returned from this store.</p>
      ) : (
        <table className={TABLE}>
          <thead>
            <tr>
              <th className={TH}>Returned</th>
              <th className={TH}>Supplier</th>
              <th className={TH}>Return / credit note</th>
              <th className={TH}>Lines</th>
              <th className={TH}>By</th>
            </tr>
          </thead>
          <tbody>
            {returns.map((r) => (
              <tr key={r.id}>
                <td className={TD}>
                  {formatDate(r.returned_on)}
                  <div className="text-[12px] text-ink-500">
                    recorded {formatDateTime(r.recorded_at)}
                  </div>
                </td>
                <td className={TD}>{r.supplier}</td>
                <td className={TD}>
                  {r.reference}
                  <div className="text-[12px] text-ink-700">
                    {r.reason_label}
                    {r.receipt_reference && ` — delivery ${r.receipt_reference}`}
                  </div>
                  {r.note && <div className="text-[12px] text-ink-700">{r.note}</div>}
                </td>
                <td className={TD}>
                  <ul className="flex flex-col gap-0.5">
                    {r.lines.map((l) => (
                      <li key={l.id}>
                        {l.quantity} × {l.drug_name}, batch {l.batch_number}
                      </li>
                    ))}
                  </ul>
                </td>
                <td className={TD}>{r.returned_by_name || "—"}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </Card>
  );
}

interface TransferLineDraft {
  key: string;
  stock_item: string;
  quantity: string;
}

function emptyTransferLine(): TransferLineDraft {
  return { key: newRequestId(), stock_item: "", quantity: "" };
}

/** Move in-date stock to another store, sent and received in one step. Only
 * stores the user can open are offered (the server checks it too). */
export function TransferForm({
  store,
  stores,
  stock,
  onTransferred,
}: {
  store: Store;
  stores: Store[];
  stock: StockItem[];
  onTransferred: () => void;
}) {
  const { accessToken } = useAuth();
  const [open, setOpen] = useState(false);
  const [toStore, setToStore] = useState("");
  const [transferredOn, setTransferredOn] = useState(todayLocal);
  const [note, setNote] = useState("");
  const [lines, setLines] = useState<TransferLineDraft[]>(() => [emptyTransferLine()]);
  const [requestId, setRequestId] = useState(newRequestId);
  const [confirming, setConfirming] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState<StockTransfer | null>(null);
  const [held, setHeld] = useState<Held | null>(null);

  const destinations = stores.filter((s) => s.id !== store.id);
  // Expired batches are returned or destroyed, never moved.
  const available = stock.filter((b) => b.quantity_on_hand > 0 && daysUntil(b.expiry_date) >= 0);
  const byId = useMemo(() => new Map(stock.map((b) => [b.id, b])), [stock]);
  const today = todayLocal();

  const updateLine = (key: string, patch: Partial<TransferLineDraft>) =>
    setLines((current) => current.map((l) => (l.key === key ? { ...l, ...patch } : l)));

  const missing: string[] = [];
  if (!toStore) missing.push("the store to transfer to");
  if (!transferredOn) missing.push("date");
  else if (transferredOn > today) missing.push("a date that is not in the future");
  const chosen = new Set<string>();
  lines.forEach((l, i) => {
    const n = i + 1;
    const batch = byId.get(l.stock_item);
    if (!batch) missing.push(`line ${n}: batch`);
    else if (chosen.has(batch.id)) missing.push(`line ${n}: a batch not on another line`);
    if (batch) chosen.add(batch.id);
    if (!isWholeAboveZero(l.quantity)) missing.push(`line ${n}: quantity (a whole number above 0)`);
    else if (batch && Number(l.quantity) > batch.quantity_on_hand)
      missing.push(`line ${n}: no more than the ${batch.quantity_on_hand} on hand`);
  });

  function reset() {
    setToStore("");
    setTransferredOn(todayLocal());
    setNote("");
    setLines([emptyTransferLine()]);
    setRequestId(newRequestId());
    setConfirming(false);
  }

  async function submit() {
    if (!accessToken) return;
    setBusy(true);
    setError(null);
    try {
      const saved = await transferStock(accessToken, {
        from_store: store.id,
        to_store: toStore,
        transferred_on: transferredOn,
        note: note.trim(),
        client_request_id: requestId,
        lines: lines.map((l) => ({ stock_item: l.stock_item, quantity: Number(l.quantity) })),
      });
      setHeld(isHeld(saved) ? saved : null);
      setDone(isHeld(saved) ? null : saved);
      reset();
      setOpen(false);
      onTransferred();
    } catch (e) {
      setConfirming(false);
      setError(errorText(e, "Couldn't reach the server. Nothing was lost — try again."));
    } finally {
      setBusy(false);
    }
  }

  if (!open) {
    return (
      <div className="flex flex-col gap-3">
        {held && <HeldCallout held={held} />}
        {done && (
          <Callout tone="success" role="status">
            Transferred {done.lines.reduce((sum, l) => sum + l.quantity, 0)} unit(s) on{" "}
            {done.lines.length} line(s) from {done.from_store_name} to {done.to_store_name}.
          </Callout>
        )}
        <div>
          <button
            type="button"
            className={BTN_GHOST}
            disabled={available.length === 0 || destinations.length === 0}
            onClick={() => {
              setDone(null);
              setOpen(true);
            }}
          >
            Transfer to another store
          </button>
        </div>
      </div>
    );
  }

  const totalUnits = lines.reduce((sum, l) => sum + (Number(l.quantity) || 0), 0);
  const destination = destinations.find((s) => s.id === toStore);

  return (
    <Card title={`Transfer stock from ${store.name}`}>
      <div className="flex flex-col gap-4">
        <div className="grid gap-3 sm:grid-cols-3">
          <Field label="To store" htmlFor="trf-to">
            <select
              id="trf-to"
              className={INPUT}
              value={toStore}
              onChange={(e) => setToStore(e.target.value)}
            >
              <option value="">Choose…</option>
              {destinations.map((s) => (
                <option key={s.id} value={s.id}>
                  {s.name}
                </option>
              ))}
            </select>
          </Field>
          <Field label="Date" htmlFor="trf-date">
            <input
              id="trf-date"
              type="date"
              className={INPUT}
              value={transferredOn}
              max={today}
              onChange={(e) => setTransferredOn(e.target.value)}
            />
          </Field>
        </div>

        <div className="flex flex-col gap-3">
          {lines.map((line, i) => {
            const batch = byId.get(line.stock_item);
            return (
              <div
                key={line.key}
                className="flex flex-col gap-3 rounded-lg border border-surface-border p-3"
              >
                <div className="flex items-center justify-between text-xs font-semibold uppercase tracking-wide text-ink-700">
                  Line {i + 1}
                  {lines.length > 1 && (
                    <button
                      type="button"
                      className={`${BTN_GHOST} ${BTN_SM}`}
                      onClick={() => setLines((c) => c.filter((l) => l.key !== line.key))}
                    >
                      Remove
                    </button>
                  )}
                </div>
                <div className="grid gap-3 sm:grid-cols-3">
                  <Field label="Batch" htmlFor={`trf-batch-${line.key}`} className="sm:col-span-2">
                    <select
                      id={`trf-batch-${line.key}`}
                      className={INPUT}
                      value={line.stock_item}
                      onChange={(e) => updateLine(line.key, { stock_item: e.target.value })}
                    >
                      <option value="">Choose…</option>
                      {available.map((b) => (
                        <option key={b.id} value={b.id}>
                          {b.drug_label} — batch {b.batch_number}, exp {formatDate(b.expiry_date)},{" "}
                          {b.quantity_on_hand} on hand
                        </option>
                      ))}
                    </select>
                  </Field>
                  <Field label="Quantity (units)" htmlFor={`trf-qty-${line.key}`}>
                    <input
                      id={`trf-qty-${line.key}`}
                      type="number"
                      min={1}
                      max={batch?.quantity_on_hand}
                      step={1}
                      inputMode="numeric"
                      className={INPUT}
                      value={line.quantity}
                      onChange={(e) => updateLine(line.key, { quantity: e.target.value })}
                    />
                  </Field>
                </div>
              </div>
            );
          })}
          <div>
            <button
              type="button"
              className={`${BTN_GHOST} ${BTN_SM}`}
              disabled={lines.length >= 100}
              onClick={() => setLines((c) => [...c, emptyTransferLine()])}
            >
              Add a line
            </button>
          </div>
        </div>

        <Field label="Note (optional)" htmlFor="trf-note">
          <textarea
            spellCheck
            autoCorrect="on"
            id="trf-note"
            className={INPUT}
            rows={2}
            maxLength={2000}
            value={note}
            onChange={(e) => setNote(e.target.value)}
          />
        </Field>

        <ErrorNote>{error}</ErrorNote>
        {missing.length > 0 && (
          <p className="text-[12.5px] text-ink-700">Still needed: {missing.join("; ")}.</p>
        )}

        {confirming ? (
          <Callout tone="warning" label="Confirm">
            <p>
              Move {totalUnits} unit(s) on {lines.length} line(s) from {store.name} to{" "}
              {destination?.name}? A transfer can&apos;t be edited; a wrong one is undone by a
              transfer back.
            </p>
            <div className="mt-2 flex gap-2">
              <button type="button" className={BTN} disabled={busy} onClick={() => void submit()}>
                {busy ? "Transferring…" : "Yes, transfer"}
              </button>
              <button
                type="button"
                className={BTN_GHOST}
                disabled={busy}
                onClick={() => setConfirming(false)}
              >
                Back
              </button>
            </div>
          </Callout>
        ) : (
          <div className="flex gap-2">
            <button
              type="button"
              className={BTN}
              disabled={missing.length > 0}
              onClick={() => setConfirming(true)}
            >
              Transfer
            </button>
            <button
              type="button"
              className={BTN_GHOST}
              onClick={() => {
                reset();
                setError(null);
                setOpen(false);
              }}
            >
              Cancel
            </button>
          </div>
        )}
      </div>
    </Card>
  );
}

export function TransfersCard({ store, transfers }: { store: Store; transfers: StockTransfer[] }) {
  return (
    <Card title="Transfers in and out" bodyClassName="overflow-x-auto">
      {transfers.length === 0 ? (
        <p className="p-[18px] text-sm text-ink-700">No transfers into or out of this store.</p>
      ) : (
        <table className={TABLE}>
          <thead>
            <tr>
              <th className={TH}>Date</th>
              <th className={TH}>Direction</th>
              <th className={TH}>Lines</th>
              <th className={TH}>By</th>
            </tr>
          </thead>
          <tbody>
            {transfers.map((t) => {
              const out = t.from_store === store.id;
              return (
                <tr key={t.id}>
                  <td className={TD}>
                    {formatDate(t.transferred_on)}
                    <div className="text-[12px] text-ink-500">
                      recorded {formatDateTime(t.recorded_at)}
                    </div>
                  </td>
                  <td className={TD}>
                    {out ? `Out to ${t.to_store_name}` : `In from ${t.from_store_name}`}
                    {t.note && <div className="text-[12px] text-ink-700">{t.note}</div>}
                  </td>
                  <td className={TD}>
                    <ul className="flex flex-col gap-0.5">
                      {t.lines.map((l) => (
                        <li key={l.id}>
                          {l.quantity} × {l.drug_name}, batch {l.batch_number}
                        </li>
                      ))}
                    </ul>
                  </td>
                  <td className={TD}>{t.transferred_by_name || "—"}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      )}
    </Card>
  );
}
