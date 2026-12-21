import { useCallback, useEffect, useState } from "react";
import { useAuth } from "../../auth/useAuth";
import { EmptyState } from "../../components/EmptyState";
import {
  cancelStockRequest,
  createStockRequest,
  isHeld,
  listStock,
  listStockRequests,
  listStores,
  searchDrugIndex,
  transferStock,
  type DrugIndexEntry,
  type Held,
  type StockRequest,
  type Store,
} from "../../lib/pharmacyApi";
import { formatDateTime, newRequestId } from "../care/shared/format";
import { BTN, BTN_GHOST, BTN_SM, INPUT, TABLE, TD, TH } from "../care/shared/styles";
import { Card, ErrorNote, Field, PageHeader, StatusPill } from "../care/shared/ui";
import { errorText } from "../care/triage/helpers";
import { HeldCallout } from "./PharmacyControlledPage";
import { todayLocal } from "./pharmacyDates";
import { useCanManagePharmacy } from "./pharmacyAccess";

const TONE = {
  OPEN: "warning",
  PART_ISSUED: "info",
  ISSUED: "success",
  CANCELLED: "neutral",
} as const;

/** Ward stock requests (apps/pharmacy/requests.py): a ward asks a pharmacy
 * store for medicines; the pharmacy issues them as transfers. */
export function PharmacyRequestsPage() {
  const { accessToken } = useAuth();
  const canIssue = useCanManagePharmacy();
  const [stores, setStores] = useState<Store[]>([]);
  const [rows, setRows] = useState<StockRequest[] | null>(null);
  const [showClosed, setShowClosed] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(() => {
    if (!accessToken) return;
    Promise.all([
      listStores(accessToken),
      listStockRequests(accessToken, showClosed ? undefined : "OPEN,PART_ISSUED"),
    ])
      .then(([s, r]) => {
        setStores(s.results);
        setRows(r.results);
        setError(null);
      })
      .catch((e) => setError(errorText(e, "Couldn't load stock requests.")));
  }, [accessToken, showClosed]);

  useEffect(load, [load]);

  return (
    <div className="mx-auto max-w-6xl space-y-4 p-6">
      <PageHeader
        title="Ward stock requests"
        subtitle="A ward or sub-store asks a pharmacy store for medicines. The pharmacy issues them as a transfer, in one go or in parts."
      />
      <ErrorNote>{error}</ErrorNote>
      <AskForm stores={stores} onDone={load} />
      <Card
        title={showClosed ? "All requests" : "Waiting to be issued"}
        aside={
          <label className="flex items-center gap-2 text-[13px] text-ink-700">
            <input
              type="checkbox"
              checked={showClosed}
              onChange={(e) => setShowClosed(e.target.checked)}
            />
            Include issued and cancelled
          </label>
        }
      >
        {rows !== null && rows.length === 0 && (
          <EmptyState title="No requests waiting">Nothing has been asked for.</EmptyState>
        )}
        <div className="space-y-3">
          {rows?.map((r) => (
            <RequestRow key={r.id} request={r} canIssue={canIssue} onDone={load} />
          ))}
        </div>
      </Card>
    </div>
  );
}

function AskForm({ stores, onDone }: { stores: Store[]; onDone: () => void }) {
  const { accessToken } = useAuth();
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const [note, setNote] = useState("");
  const [query, setQuery] = useState("");
  const [matches, setMatches] = useState<DrugIndexEntry[]>([]);
  const [lines, setLines] = useState<{ drug: DrugIndexEntry; quantity: number }[]>([]);
  const [requestId, setRequestId] = useState(newRequestId);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function search() {
    if (!accessToken || query.trim().length < 2) return;
    try {
      setMatches(await searchDrugIndex(accessToken, query.trim(), ["PRODUCT", "LOCAL"]));
    } catch (e) {
      setError(errorText(e, "Couldn't search the drug index."));
    }
  }

  function add(drug: DrugIndexEntry) {
    setLines((ls) =>
      ls.some((l) => l.drug.code === drug.code) ? ls : [...ls, { drug, quantity: 1 }],
    );
    setMatches([]);
    setQuery("");
  }

  async function send() {
    if (!accessToken) return;
    setBusy(true);
    setError(null);
    try {
      await createStockRequest(accessToken, {
        requesting_store: to,
        supplying_store: from,
        note,
        client_request_id: requestId,
        lines: lines.map((l) => ({ drug: l.drug.code, quantity: l.quantity })),
      });
      setLines([]);
      setNote("");
      setRequestId(newRequestId());
      onDone();
    } catch (e) {
      setError(errorText(e, "Couldn't send the request."));
    } finally {
      setBusy(false);
    }
  }

  const ready = from && to && from !== to && lines.length > 0 && lines.every((l) => l.quantity > 0);

  return (
    <Card title="Ask for stock">
      <div className="space-y-3">
        <ErrorNote>{error}</ErrorNote>
        <div className="grid gap-3 sm:grid-cols-2">
          <Field label="Store asking (yours)" htmlFor="req-to">
            <select
              id="req-to"
              className={INPUT}
              value={to}
              onChange={(e) => setTo(e.target.value)}
            >
              <option value="">Choose…</option>
              {stores.map((s) => (
                <option key={s.id} value={s.id}>
                  {s.name}
                </option>
              ))}
            </select>
          </Field>
          <Field label="Ask this store" htmlFor="req-from">
            <select
              id="req-from"
              className={INPUT}
              value={from}
              onChange={(e) => setFrom(e.target.value)}
            >
              <option value="">Choose…</option>
              {stores
                .filter((s) => s.id !== to)
                .map((s) => (
                  <option key={s.id} value={s.id}>
                    {s.name}
                  </option>
                ))}
            </select>
          </Field>
        </div>
        <Field label="Add a medicine" htmlFor="req-drug">
          <div className="flex gap-2">
            <input
              id="req-drug"
              className={INPUT}
              value={query}
              placeholder="Name, at least 2 letters"
              onChange={(e) => setQuery(e.target.value)}
              onKeyDown={(e) => e.key === "Enter" && (e.preventDefault(), search())}
            />
            <button type="button" className={BTN_GHOST} onClick={search}>
              Search
            </button>
          </div>
        </Field>
        {matches.length > 0 && (
          <ul className="max-h-48 overflow-y-auto rounded-lg border border-surface-border">
            {matches.map((m) => (
              <li key={m.code}>
                <button
                  type="button"
                  className="w-full px-3 py-2 text-left text-sm hover:bg-surface-muted"
                  onClick={() => add(m)}
                >
                  {m.label}
                </button>
              </li>
            ))}
          </ul>
        )}
        {lines.length > 0 && (
          <div className="overflow-x-auto">
            <table className={TABLE}>
              <thead>
                <tr>
                  <th className={TH}>Medicine</th>
                  <th className={TH}>Quantity</th>
                  <th className={TH}>
                    <span className="sr-only">Remove</span>
                  </th>
                </tr>
              </thead>
              <tbody>
                {lines.map((l, i) => (
                  <tr key={l.drug.code}>
                    <td className={TD}>{l.drug.label}</td>
                    <td className={TD}>
                      <input
                        type="number"
                        min={1}
                        aria-label={`Quantity of ${l.drug.label}`}
                        className={`${INPUT} w-28`}
                        value={l.quantity}
                        onChange={(e) =>
                          setLines((ls) =>
                            ls.map((x, j) =>
                              j === i ? { ...x, quantity: Number(e.target.value) } : x,
                            ),
                          )
                        }
                      />
                    </td>
                    <td className={TD}>
                      <button
                        type="button"
                        className={BTN_SM}
                        onClick={() => setLines((ls) => ls.filter((_, j) => j !== i))}
                      >
                        Remove
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        <Field label="Note (optional)" htmlFor="req-note">
          <input
            id="req-note"
            className={INPUT}
            value={note}
            onChange={(e) => setNote(e.target.value)}
          />
        </Field>
        <button type="button" className={BTN} disabled={!ready || busy} onClick={send}>
          {busy ? "Sending…" : "Send request"}
        </button>
      </div>
    </Card>
  );
}

function RequestRow({
  request: r,
  canIssue,
  onDone,
}: {
  request: StockRequest;
  canIssue: boolean;
  onDone: () => void;
}) {
  const { accessToken } = useAuth();
  const [mode, setMode] = useState<"" | "issue" | "cancel">("");
  const [plan, setPlan] = useState<
    { stock_item: string; label: string; available: number; quantity: number }[]
  >([]);
  const [reason, setReason] = useState("");
  const [held, setHeld] = useState<Held | null>(null);
  const [requestId, setRequestId] = useState(newRequestId);
  const [error, setError] = useState<string | null>(null);
  const open = r.status === "OPEN" || r.status === "PART_ISSUED";

  // Suggest batches first-expiry-first from the supplying store; the pharmacist can change each.
  async function startIssue() {
    if (!accessToken) return;
    setError(null);
    try {
      const today = todayLocal();
      const stock = (await listStock(accessToken, r.supplying_store)).results
        .filter((b) => b.expiry_date > today && b.quantity_on_hand > 0)
        .sort((a, b) => a.expiry_date.localeCompare(b.expiry_date));
      const next: typeof plan = [];
      for (const line of r.lines.filter((l) => l.remaining > 0)) {
        let left = line.remaining;
        for (const b of stock.filter((s) => s.drug === line.drug)) {
          const take = Math.min(left, b.quantity_on_hand);
          next.push({
            stock_item: b.id,
            label: `${b.drug_label} · batch ${b.batch_number} · exp ${b.expiry_date}`,
            available: b.quantity_on_hand,
            quantity: take,
          });
          left -= take;
          if (left === 0) break;
        }
      }
      setPlan(next);
      setMode("issue");
    } catch (e) {
      setError(errorText(e, "Couldn't load the store's stock."));
    }
  }

  async function issue() {
    if (!accessToken) return;
    setError(null);
    try {
      const result = await transferStock(accessToken, {
        from_store: r.supplying_store,
        to_store: r.requesting_store,
        transferred_on: todayLocal(),
        note: `Issued against request from ${r.requesting_store_name}`,
        client_request_id: requestId,
        stock_request: r.id,
        lines: plan
          .filter((p) => p.quantity > 0)
          .map(({ stock_item, quantity }) => ({ stock_item, quantity })),
      });
      setRequestId(newRequestId());
      if (isHeld(result)) {
        setHeld(result);
        return;
      }
      setMode("");
      onDone();
    } catch (e) {
      setError(errorText(e, "Couldn't issue the stock."));
    }
  }

  async function cancel() {
    if (!accessToken) return;
    try {
      await cancelStockRequest(accessToken, r.id, reason);
      onDone();
    } catch (e) {
      setError(errorText(e, "Couldn't cancel the request."));
    }
  }

  return (
    <div className="rounded-lg border border-surface-border p-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <span className="font-medium text-ink-900">{r.requesting_store_name}</span>
          <span className="text-ink-500"> asks </span>
          <span className="font-medium text-ink-900">{r.supplying_store_name}</span>
          <div className="text-[12px] text-ink-500">
            {r.requested_by_name} · {formatDateTime(r.requested_at)}
            {r.note && ` · ${r.note}`}
            {r.cancel_reason && ` · Cancelled: ${r.cancel_reason}`}
          </div>
        </div>
        <div className="flex items-center gap-2">
          <StatusPill tone={TONE[r.status]}>{r.status_label}</StatusPill>
          {open && canIssue && mode === "" && (
            <button type="button" className={BTN_SM} onClick={startIssue}>
              Issue
            </button>
          )}
          {open && mode === "" && (
            <button type="button" className={BTN_SM} onClick={() => setMode("cancel")}>
              Cancel request
            </button>
          )}
        </div>
      </div>
      <ul className="mt-2 text-sm text-ink-700">
        {r.lines.map((l) => (
          <li key={l.id}>
            {l.drug_label}: {l.quantity} asked
            {l.issued > 0 && `, ${l.issued} issued`}
          </li>
        ))}
      </ul>
      <ErrorNote>{error}</ErrorNote>
      {held && <HeldCallout held={held} />}
      {mode === "issue" && (
        <div className="mt-3 space-y-2">
          {plan.length === 0 ? (
            <p className="text-sm text-ink-700">
              The supplying store has no in-date stock of these medicines.
            </p>
          ) : (
            <div className="overflow-x-auto">
              <table className={TABLE}>
                <thead>
                  <tr>
                    <th className={TH}>Batch</th>
                    <th className={TH}>On hand</th>
                    <th className={TH}>Issue</th>
                  </tr>
                </thead>
                <tbody>
                  {plan.map((p, i) => (
                    <tr key={p.stock_item}>
                      <td className={TD}>{p.label}</td>
                      <td className={TD}>{p.available}</td>
                      <td className={TD}>
                        <input
                          type="number"
                          min={0}
                          max={p.available}
                          aria-label={`Quantity to issue from ${p.label}`}
                          className={`${INPUT} w-24`}
                          value={p.quantity}
                          onChange={(e) =>
                            setPlan((ps) =>
                              ps.map((x, j) =>
                                j === i ? { ...x, quantity: Number(e.target.value) } : x,
                              ),
                            )
                          }
                        />
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          <div className="flex gap-2">
            <button
              type="button"
              className={BTN}
              disabled={!plan.some((p) => p.quantity > 0)}
              onClick={issue}
            >
              Issue now
            </button>
            <button type="button" className={BTN_GHOST} onClick={() => setMode("")}>
              Back
            </button>
          </div>
        </div>
      )}
      {mode === "cancel" && (
        <div className="mt-3 flex flex-wrap items-end gap-2">
          <Field label="Why is it cancelled?" htmlFor={`cancel-${r.id}`}>
            <input
              id={`cancel-${r.id}`}
              className={INPUT}
              value={reason}
              onChange={(e) => setReason(e.target.value)}
            />
          </Field>
          <button type="button" className={BTN} disabled={!reason.trim()} onClick={cancel}>
            Cancel request
          </button>
          <button type="button" className={BTN_GHOST} onClick={() => setMode("")}>
            Back
          </button>
        </div>
      )}
    </div>
  );
}
