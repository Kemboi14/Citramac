import { useCallback, useEffect, useMemo, useState } from "react";
import { useAuth } from "../../auth/useAuth";
import { DocumentActions } from "../../components/DocumentActions";
import { useCanManagePharmacy } from "./pharmacyAccess";
import {
  DRUG_KIND_SHORT,
  STORE_TYPES,
  createStore,
  listAdjustments,
  listReceipts,
  listReturns,
  listStockTakes,
  listTransfers,
  listStock,
  listStores,
  receiveStock,
  searchDrugIndex,
  type DrugIndexEntry,
  type StockAdjustment,
  type StockItem,
  type StockReceipt,
  type Store,
  type SupplierReturn,
  type StockTake,
  type StockTransfer,
  isHeld,
  listMedicinePacks,
  type Held,
  type MedicinePack,
} from "../../lib/pharmacyApi";
import { formatDate, formatDateTime, newRequestId } from "../care/shared/format";
import { BTN, BTN_GHOST, BTN_SM, INPUT, TABLE, TD, TH } from "../care/shared/styles";
import { Callout, Card, ErrorNote, Field, PageHeader, StatusPill } from "../care/shared/ui";
import { errorText } from "../care/triage/helpers";
import {
  AdjustBatchForm,
  AdjustmentsCard,
  ReturnToSupplierForm,
  ReturnsCard,
  TransferForm,
  TransfersCard,
} from "./PharmacyStockCorrections";
import { HeldCallout } from "./PharmacyControlledPage";
import { PackSizesCard, StockLevelsCard, StockValueCard } from "./PharmacyStockLevels";
import { StockTakeCard } from "./PharmacyStockTake";
import { daysUntil, todayLocal } from "./pharmacyDates";

/** Batches expiring within this many days are flagged on the stock list. */
const EXPIRY_WARNING_DAYS = 90;

function ExpiryPill({ expiry }: { expiry: string }) {
  const days = daysUntil(expiry);
  if (days < 0) return <StatusPill tone="danger">Expired</StatusPill>;
  if (days <= EXPIRY_WARNING_DAYS)
    return <StatusPill tone="warning">Expires in {days} d</StatusPill>;
  return null;
}

interface LineDraft {
  key: string;
  drug: DrugIndexEntry | null;
  query: string;
  matches: DrugIndexEntry[];
  batch_number: string;
  expiry_date: string;
  quantity: string;
  /** Packs received, when the medicine has a pack size; fills in the quantity. */
  packs: string;
  /** Cost per unit, KES (optional). */
  unit_cost: string;
}

function emptyLine(): LineDraft {
  return {
    key: newRequestId(),
    drug: null,
    query: "",
    matches: [],
    batch_number: "",
    expiry_date: "",
    quantity: "",
    packs: "",
    unit_cost: "",
  };
}

function drugLabel(d: DrugIndexEntry) {
  return d.kind === "LOCAL" ? `${d.label} — ${DRUG_KIND_SHORT.LOCAL}` : d.label;
}

/**
 * Pharmacy stock: what each store holds, receiving a delivery into it, and
 * correcting it afterwards (an adjustment to one batch, or a return to the
 * supplier). A delivery is one goods-received record (supplier, delivery note /
 * invoice, date); each line adds to a batch or opens it. Stock changes only
 * through these movements, so the stock list is always explained by what was
 * received, dispensed, adjusted and returned. Inventory, not patient data.
 */
export function PharmacyStockPage() {
  const { accessToken } = useAuth();
  const canManage = useCanManagePharmacy();

  const [stores, setStores] = useState<Store[] | null>(null);
  const [storeId, setStoreId] = useState("");
  const [stock, setStock] = useState<StockItem[]>([]);
  const [receipts, setReceipts] = useState<StockReceipt[]>([]);
  const [adjustments, setAdjustments] = useState<StockAdjustment[]>([]);
  const [returns, setReturns] = useState<SupplierReturn[]>([]);
  const [transfers, setTransfers] = useState<StockTransfer[]>([]);
  const [stockTakes, setStockTakes] = useState<StockTake[]>([]);
  const [adjustingId, setAdjustingId] = useState<string | null>(null);
  const [adjusted, setAdjusted] = useState<StockAdjustment | Held | null>(null);
  const [showEmpty, setShowEmpty] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [loaded, setLoaded] = useState(0);

  const loadStores = useCallback(async () => {
    if (!accessToken) return;
    try {
      const res = await listStores(accessToken);
      setStores(res.results);
      setStoreId((current) =>
        current && res.results.some((s) => s.id === current) ? current : (res.results[0]?.id ?? ""),
      );
    } catch (e) {
      setError(errorText(e, "Couldn't load the stores."));
    }
  }, [accessToken]);

  const loadStore = useCallback(async () => {
    if (!accessToken || !storeId) return;
    try {
      const [s, r, a, ret, trf, takes] = await Promise.all([
        listStock(accessToken, storeId),
        listReceipts(accessToken, storeId),
        listAdjustments(accessToken, storeId),
        listReturns(accessToken, storeId),
        listTransfers(accessToken, storeId),
        listStockTakes(accessToken, storeId),
      ]);
      setStock(s.results);
      setReceipts(r.results);
      setAdjustments(a.results);
      setReturns(ret.results);
      setTransfers(trf.results);
      setStockTakes(takes.results);
      setLoaded((n) => n + 1);
    } catch (e) {
      setError(errorText(e, "Couldn't load this store's stock."));
    }
  }, [accessToken, storeId]);

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- fetch on mount.
    void loadStores();
  }, [loadStores]);
  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- fetch when the store changes.
    void loadStore();
  }, [loadStore]);

  const store = stores?.find((s) => s.id === storeId) ?? null;
  const shownStock = showEmpty ? stock : stock.filter((b) => b.quantity_on_hand > 0);
  const adjusting = stock.find((b) => b.id === adjustingId) ?? null;
  // While a stock-take is open the count is blind: the on-hand figures are hidden here.
  const counting = stockTakes.some((t) => t.status === "OPEN");

  return (
    <div className="flex flex-col gap-5">
      <PageHeader
        eyebrow="Pharmacy & medication"
        title="Stock & receiving"
        subtitle="Receive deliveries, move stock between stores, correct it and return it to suppliers."
      />
      <ErrorNote>{error}</ErrorNote>

      {stores !== null && stores.length === 0 && (
        <Callout tone="warning">
          There are no pharmacy stores yet.{" "}
          {canManage
            ? "Add one below before receiving stock."
            : "Ask a pharmacist or the Org Admin to add one."}
        </Callout>
      )}

      {stores !== null && stores.length > 0 && (
        <div className="flex flex-wrap items-end gap-3">
          <Field label="Store" htmlFor="stock-store" className="w-72">
            <select
              id="stock-store"
              className={INPUT}
              value={storeId}
              onChange={(e) => {
                setStoreId(e.target.value);
                setAdjustingId(null);
                setAdjusted(null);
              }}
            >
              {stores.map((s) => (
                <option key={s.id} value={s.id}>
                  {s.name} — {STORE_TYPES.find((t) => t.value === s.store_type)?.label}
                </option>
              ))}
            </select>
          </Field>
        </div>
      )}

      {store && (
        <StockLevelsCard
          key={`levels-${store.id}`}
          store={store}
          stock={stock}
          canManage={canManage}
          version={loaded}
        />
      )}

      {store && <StockValueCard key={`value-${store.id}`} store={store} version={loaded} />}

      {canManage && store && (
        <ReceiveStockForm
          key={store.id}
          store={store}
          onReceived={() => {
            setError(null);
            void loadStore();
          }}
        />
      )}

      {canManage && store && (
        <ReturnToSupplierForm
          key={`return-${store.id}`}
          store={store}
          stock={stock}
          receipts={receipts}
          onReturned={() => {
            setError(null);
            void loadStore();
          }}
        />
      )}

      {canManage && store && (
        <StockTakeCard
          key={`take-${store.id}`}
          store={store}
          stockTakes={stockTakes}
          onChanged={() => {
            setError(null);
            void loadStore();
          }}
        />
      )}

      {canManage && store && stores && (
        <TransferForm
          key={`transfer-${store.id}`}
          store={store}
          stores={stores}
          stock={stock}
          onTransferred={() => {
            setError(null);
            void loadStore();
          }}
        />
      )}

      {adjusted && !adjusting && isHeld(adjusted) && <HeldCallout held={adjusted} />}
      {adjusted && !adjusting && !isHeld(adjusted) && (
        <Callout tone="success" role="status">
          {adjusted.reason_label}: {adjusted.quantity > 0 ? "+" : ""}
          {adjusted.quantity} on {adjusted.drug_name}, batch {adjusted.batch_number}.
        </Callout>
      )}

      {canManage && adjusting && (
        <AdjustBatchForm
          key={adjusting.id}
          batch={adjusting}
          receipts={receipts}
          onCancel={() => setAdjustingId(null)}
          onDone={(a) => {
            setAdjusted(a);
            setAdjustingId(null);
            setError(null);
            void loadStore();
          }}
        />
      )}

      {store && (
        <Card
          title={`Stock on hand — ${store.name}${counting ? " (figures hidden during the stock-take)" : ""}`}
          aside={
            <div className="flex flex-wrap items-center gap-3">
              {canManage && !counting && (
                <DocumentActions
                  path={`/pharmacy/stock-items/print/?store=${encodeURIComponent(store.id)}`}
                  filename={`stock-${store.name}`}
                  label={`Stock on hand — ${store.name}`}
                  formats={["pdf", "xlsx", "csv"]}
                />
              )}
              <label className="flex items-center gap-2 text-[12.5px] font-normal text-ink-700">
                <input
                  type="checkbox"
                  checked={showEmpty}
                  onChange={(e) => setShowEmpty(e.target.checked)}
                />
                Show empty batches
              </label>
            </div>
          }
          bodyClassName="overflow-x-auto"
        >
          {shownStock.length === 0 ? (
            <p className="p-[18px] text-sm text-ink-700">Nothing in stock in this store.</p>
          ) : (
            <table className={TABLE}>
              <thead>
                <tr>
                  <th className={TH}>Medicine</th>
                  <th className={TH}>Batch</th>
                  <th className={TH}>Expiry</th>
                  <th className={`${TH} text-right`}>On hand</th>
                  {canManage && (
                    <th className={TH}>
                      <span className="sr-only">Actions</span>
                    </th>
                  )}
                </tr>
              </thead>
              <tbody>
                {shownStock.map((b) => (
                  <tr key={b.id}>
                    <td className={TD}>{b.drug_label}</td>
                    <td className={TD}>{b.batch_number}</td>
                    <td className={TD}>
                      <div className="flex flex-wrap items-center gap-2">
                        {formatDate(b.expiry_date)}
                        <ExpiryPill expiry={b.expiry_date} />
                      </div>
                    </td>
                    <td className={`${TD} text-right tabular-nums`}>
                      {counting ? "—" : b.quantity_on_hand}
                    </td>
                    {canManage && (
                      <td className={`${TD} text-right`}>
                        <button
                          type="button"
                          className={`${BTN_GHOST} ${BTN_SM}`}
                          onClick={() => {
                            setAdjusted(null);
                            setAdjustingId(b.id);
                          }}
                        >
                          Adjust
                        </button>
                      </td>
                    )}
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </Card>
      )}

      {store && (
        <Card title="Recent deliveries" bodyClassName="overflow-x-auto">
          {receipts.length === 0 ? (
            <p className="p-[18px] text-sm text-ink-700">No deliveries received into this store.</p>
          ) : (
            <table className={TABLE}>
              <thead>
                <tr>
                  <th className={TH}>Received</th>
                  <th className={TH}>Supplier</th>
                  <th className={TH}>Delivery note / invoice</th>
                  <th className={TH}>Lines</th>
                  <th className={TH}>Received by</th>
                </tr>
              </thead>
              <tbody>
                {receipts.map((r) => (
                  <tr key={r.id}>
                    <td className={TD}>
                      {formatDate(r.received_on)}
                      <div className="text-[12px] text-ink-500">
                        recorded {formatDateTime(r.recorded_at)}
                      </div>
                    </td>
                    <td className={TD}>{r.supplier}</td>
                    <td className={TD}>
                      {r.reference}
                      {r.note && <div className="text-[12px] text-ink-700">{r.note}</div>}
                    </td>
                    <td className={TD}>
                      <ul className="flex flex-col gap-0.5">
                        {r.lines.map((l) => (
                          <li key={l.id}>
                            {l.quantity} × {l.drug_name}, batch {l.batch_number}, exp{" "}
                            {formatDate(l.expiry_date)}
                          </li>
                        ))}
                      </ul>
                    </td>
                    <td className={TD}>{r.received_by_name || "—"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </Card>
      )}

      {store && <AdjustmentsCard adjustments={adjustments} />}
      {store && <ReturnsCard returns={returns} />}
      {store && <TransfersCard store={store} transfers={transfers} />}

      {store && <PackSizesCard stock={stock} canManage={canManage} />}

      {canManage && stores !== null && <AddStoreForm onAdded={loadStores} />}
    </div>
  );
}

function ReceiveStockForm({ store, onReceived }: { store: Store; onReceived: () => void }) {
  const { accessToken } = useAuth();
  const [open, setOpen] = useState(false);
  const [supplier, setSupplier] = useState("");
  const [reference, setReference] = useState("");
  const [receivedOn, setReceivedOn] = useState(todayLocal);
  const [note, setNote] = useState("");
  const [lines, setLines] = useState<LineDraft[]>(() => [emptyLine()]);
  // One id per delivery being entered: a retry after a dropped connection
  // returns the delivery already recorded instead of receiving it twice.
  const [requestId, setRequestId] = useState(newRequestId);
  const [confirming, setConfirming] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState<StockReceipt | null>(null);
  const [held, setHeld] = useState<Held | null>(null);
  const [packs, setPacks] = useState<Map<string, MedicinePack>>(new Map());

  useEffect(() => {
    if (!accessToken || !open) return;
    let cancelled = false;
    listMedicinePacks(accessToken)
      .then((r) => !cancelled && setPacks(new Map(r.packs.map((p) => [p.drug, p]))))
      .catch(() => undefined); // packs are optional: the form works in units without them
    return () => {
      cancelled = true;
    };
  }, [accessToken, open]);

  const updateLine = (key: string, patch: Partial<LineDraft>) =>
    setLines((current) => current.map((l) => (l.key === key ? { ...l, ...patch } : l)));

  async function search(line: LineDraft) {
    if (!accessToken || line.query.trim().length < 2) return;
    try {
      const matches = await searchDrugIndex(accessToken, line.query.trim(), ["PRODUCT", "LOCAL"]);
      updateLine(line.key, { matches });
      if (matches.length === 0) setError(`No medicine in the drug index matches “${line.query}”.`);
      else setError(null);
    } catch (e) {
      setError(errorText(e, "Couldn't search the drug index."));
    }
  }

  const today = todayLocal();
  const missing = useMemo(() => {
    const out: string[] = [];
    if (!supplier.trim()) out.push("supplier");
    if (!reference.trim()) out.push("delivery note or invoice number");
    if (!receivedOn) out.push("date received");
    else if (receivedOn > today) out.push("a date received that is not in the future");
    lines.forEach((l, i) => {
      const n = i + 1;
      if (!l.drug) out.push(`line ${n}: medicine`);
      if (!l.batch_number.trim()) out.push(`line ${n}: batch number`);
      if (!l.expiry_date) out.push(`line ${n}: expiry date`);
      else if (l.expiry_date < today) out.push(`line ${n}: an expiry date that has not passed`);
      if (!(Number.isInteger(Number(l.quantity)) && Number(l.quantity) > 0))
        out.push(`line ${n}: quantity (a whole number above 0)`);
      if (l.unit_cost.trim() !== "" && !(Number(l.unit_cost) >= 0))
        out.push(`line ${n}: a cost per unit of 0 or more (or leave it blank)`);
    });
    return out;
  }, [supplier, reference, receivedOn, lines, today]);

  function reset() {
    setSupplier("");
    setReference("");
    setReceivedOn(todayLocal());
    setNote("");
    setLines([emptyLine()]);
    setRequestId(newRequestId());
    setConfirming(false);
  }

  async function submit() {
    if (!accessToken) return;
    setBusy(true);
    setError(null);
    try {
      const receipt = await receiveStock(accessToken, {
        store: store.id,
        supplier: supplier.trim(),
        reference: reference.trim(),
        received_on: receivedOn,
        note: note.trim(),
        client_request_id: requestId,
        lines: lines.map((l) => ({
          drug: l.drug!.code,
          batch_number: l.batch_number.trim(),
          expiry_date: l.expiry_date,
          quantity: Number(l.quantity),
          ...(l.packs.trim() ? { packs: Number(l.packs) } : {}),
          ...(l.unit_cost.trim() ? { unit_cost: l.unit_cost.trim() } : {}),
        })),
      });
      setHeld(isHeld(receipt) ? receipt : null);
      setDone(isHeld(receipt) ? null : receipt);
      reset();
      setOpen(false);
      onReceived();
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
            Received {done.lines.reduce((sum, l) => sum + l.quantity, 0)} unit(s) on{" "}
            {done.lines.length} line(s) from {done.supplier} ({done.reference}) into{" "}
            {done.store_name}.
          </Callout>
        )}
        <div>
          <button
            type="button"
            className={BTN}
            onClick={() => {
              setDone(null);
              setOpen(true);
            }}
          >
            Receive stock
          </button>
        </div>
      </div>
    );
  }

  const totalUnits = lines.reduce((sum, l) => sum + (Number(l.quantity) || 0), 0);

  return (
    <Card title={`Receive stock into ${store.name}`}>
      <div className="flex flex-col gap-4">
        <div className="grid gap-3 sm:grid-cols-3">
          <Field label="Supplier" htmlFor="rcv-supplier">
            <input
              id="rcv-supplier"
              className={INPUT}
              value={supplier}
              maxLength={200}
              onChange={(e) => setSupplier(e.target.value)}
            />
          </Field>
          <Field label="Delivery note / invoice no." htmlFor="rcv-reference">
            <input
              id="rcv-reference"
              className={INPUT}
              value={reference}
              maxLength={100}
              onChange={(e) => setReference(e.target.value)}
            />
          </Field>
          <Field label="Date received" htmlFor="rcv-date">
            <input
              id="rcv-date"
              type="date"
              className={INPUT}
              value={receivedOn}
              max={today}
              onChange={(e) => setReceivedOn(e.target.value)}
            />
          </Field>
        </div>

        <div className="flex flex-col gap-3">
          {lines.map((line, i) => (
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
              {line.drug ? (
                <div className="flex flex-wrap items-center gap-2 text-[13px] text-ink-900">
                  <span className="font-semibold">{drugLabel(line.drug)}</span>
                  <span className="text-ink-500">{line.drug.code}</span>
                  <button
                    type="button"
                    className={`${BTN_GHOST} ${BTN_SM}`}
                    onClick={() => updateLine(line.key, { drug: null, matches: [] })}
                  >
                    Change
                  </button>
                </div>
              ) : (
                <div className="flex flex-col gap-2">
                  <div className="flex flex-wrap items-end gap-2">
                    <Field
                      label="Medicine"
                      htmlFor={`rcv-q-${line.key}`}
                      className="min-w-64 flex-1"
                    >
                      <input
                        id={`rcv-q-${line.key}`}
                        className={INPUT}
                        value={line.query}
                        placeholder="Search the drug index (2+ letters)"
                        onChange={(e) => updateLine(line.key, { query: e.target.value })}
                        onKeyDown={(e) => {
                          if (e.key === "Enter") {
                            e.preventDefault();
                            void search(line);
                          }
                        }}
                      />
                    </Field>
                    <button
                      type="button"
                      className={BTN_GHOST}
                      disabled={line.query.trim().length < 2}
                      onClick={() => void search(line)}
                    >
                      Search
                    </button>
                  </div>
                  {line.matches.length > 0 && (
                    <ul className="flex max-h-48 flex-col overflow-y-auto rounded-lg border border-surface-border">
                      {line.matches.map((m) => (
                        <li key={m.code}>
                          <button
                            type="button"
                            className="w-full px-3 py-2 text-left text-[13px] hover:bg-surface-bg"
                            onClick={() => updateLine(line.key, { drug: m, matches: [] })}
                          >
                            {drugLabel(m)} <span className="text-ink-500">{m.code}</span>
                          </button>
                        </li>
                      ))}
                    </ul>
                  )}
                </div>
              )}
              <div className="grid gap-3 sm:grid-cols-3">
                <Field label="Batch number" htmlFor={`rcv-batch-${line.key}`}>
                  <input
                    id={`rcv-batch-${line.key}`}
                    className={INPUT}
                    value={line.batch_number}
                    maxLength={100}
                    onChange={(e) => updateLine(line.key, { batch_number: e.target.value })}
                  />
                </Field>
                <Field label="Expiry date" htmlFor={`rcv-exp-${line.key}`}>
                  <input
                    id={`rcv-exp-${line.key}`}
                    type="date"
                    className={INPUT}
                    min={today}
                    value={line.expiry_date}
                    onChange={(e) => updateLine(line.key, { expiry_date: e.target.value })}
                  />
                </Field>
                <Field label="Quantity (units)" htmlFor={`rcv-qty-${line.key}`}>
                  <input
                    id={`rcv-qty-${line.key}`}
                    type="number"
                    min={1}
                    step={1}
                    inputMode="numeric"
                    className={INPUT}
                    value={line.quantity}
                    onChange={(e) => updateLine(line.key, { quantity: e.target.value, packs: "" })}
                  />
                </Field>
                {line.drug && packs.has(line.drug.code) && (
                  <Field
                    label={`Packs of ${packs.get(line.drug.code)!.pack_size} (optional)`}
                    htmlFor={`rcv-packs-${line.key}`}
                  >
                    <input
                      id={`rcv-packs-${line.key}`}
                      type="number"
                      min={1}
                      step={1}
                      inputMode="numeric"
                      className={INPUT}
                      value={line.packs}
                      onChange={(e) => {
                        const size = packs.get(line.drug!.code)!.pack_size;
                        const n = Number(e.target.value);
                        updateLine(line.key, {
                          packs: e.target.value,
                          quantity: Number.isInteger(n) && n > 0 ? String(n * size) : line.quantity,
                        });
                      }}
                    />
                  </Field>
                )}
                <Field label="Cost per unit, KES (optional)" htmlFor={`rcv-cost-${line.key}`}>
                  <input
                    id={`rcv-cost-${line.key}`}
                    type="number"
                    min={0}
                    step="0.01"
                    inputMode="decimal"
                    className={INPUT}
                    value={line.unit_cost}
                    onChange={(e) => updateLine(line.key, { unit_cost: e.target.value })}
                  />
                </Field>
              </div>
            </div>
          ))}
          <div>
            <button
              type="button"
              className={`${BTN_GHOST} ${BTN_SM}`}
              disabled={lines.length >= 100}
              onClick={() => setLines((c) => [...c, emptyLine()])}
            >
              Add a line
            </button>
          </div>
        </div>

        <Field label="Note (optional)" htmlFor="rcv-note">
          <textarea
            spellCheck
            autoCorrect="on"
            id="rcv-note"
            className={INPUT}
            rows={2}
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
              Receive {totalUnits} unit(s) on {lines.length} line(s) from {supplier.trim()} (
              {reference.trim()}) into {store.name}? A delivery can&apos;t be edited once received.
            </p>
            <div className="mt-2 flex gap-2">
              <button type="button" className={BTN} disabled={busy} onClick={() => void submit()}>
                {busy ? "Receiving…" : "Yes, receive"}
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
              Receive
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

function AddStoreForm({ onAdded }: { onAdded: () => void }) {
  const { accessToken, profile } = useAuth();
  const branches = profile?.branches ?? [];
  const [open, setOpen] = useState(false);
  const [name, setName] = useState("");
  const [storeType, setStoreType] = useState("OUTPATIENT");
  const [branch, setBranch] = useState(profile?.primary_branch?.id ?? branches[0]?.id ?? "");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  if (!open) {
    return (
      <div>
        <button type="button" className={`${BTN_GHOST} ${BTN_SM}`} onClick={() => setOpen(true)}>
          Add a store
        </button>
      </div>
    );
  }

  async function save() {
    if (!accessToken) return;
    setBusy(true);
    setError(null);
    try {
      await createStore(accessToken, {
        name: name.trim(),
        store_type: storeType,
        branch: branch || null,
      });
      setName("");
      setOpen(false);
      onAdded();
    } catch (e) {
      setError(errorText(e, "Couldn't add the store."));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Card title="Add a store">
      <div className="flex flex-col gap-3">
        <div className="grid gap-3 sm:grid-cols-3">
          <Field label="Name" htmlFor="store-name">
            <input
              id="store-name"
              className={INPUT}
              value={name}
              maxLength={150}
              onChange={(e) => setName(e.target.value)}
            />
          </Field>
          <Field label="Type" htmlFor="store-type">
            <select
              id="store-type"
              className={INPUT}
              value={storeType}
              onChange={(e) => setStoreType(e.target.value)}
            >
              {STORE_TYPES.map((t) => (
                <option key={t.value} value={t.value}>
                  {t.label}
                </option>
              ))}
            </select>
          </Field>
          <Field label="Branch" htmlFor="store-branch">
            <select
              id="store-branch"
              className={INPUT}
              value={branch}
              onChange={(e) => setBranch(e.target.value)}
            >
              {branches.map((b) => (
                <option key={b.id} value={b.id}>
                  {b.name}
                </option>
              ))}
            </select>
          </Field>
        </div>
        <ErrorNote>{error}</ErrorNote>
        <div className="flex gap-2">
          <button
            type="button"
            className={BTN}
            disabled={busy || !name.trim() || !branch}
            onClick={() => void save()}
          >
            Add store
          </button>
          <button type="button" className={BTN_GHOST} onClick={() => setOpen(false)}>
            Cancel
          </button>
        </div>
      </div>
    </Card>
  );
}
